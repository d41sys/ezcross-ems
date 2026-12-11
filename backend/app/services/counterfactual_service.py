"""Counterfactual service for database-backed what-if analysis.

Phase 2: Service layer that connects counterfactual generator with database operations.

Responsibilities:
- Load simulation data from database
- Call counterfactual generator
- Store counterfactual results
- Return formatted responses
"""

from __future__ import annotations

import copy
import logging
import math
from collections.abc import Mapping, Sequence
from typing import Any, Protocol, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationStatus
from app.repositories.explanation_repository import (
    create_counterfactual,
    get_counterfactuals_by_simulation,
)
from app.repositories.simulation import get_simulation
from app.schemas.explanation import CounterfactualResponse
from app.services.optimization.algorithms.rule_based import RuleBasedAlgorithm
from app.services.optimization.counterfactual import CounterfactualGenerator
from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    AssetSpec,
    AssetTypeStr,
    HourlyDispatch,
    KPIs,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

logger = logging.getLogger(__name__)

_DEFAULT_IMPORT_PRICE_EUR_KWH = 0.25
_DEFAULT_EXPORT_PRICE_EUR_KWH = 0.10
_DEFAULT_GRID_LIMIT_KW = 100.0
_MAX_HORIZON_HOURS = 8760

_VALID_ASSET_TYPES: frozenset[str] = frozenset(
    {
        "SOLAR_PV",
        "BATTERY",
        "HEAT_PUMP",
        "EV_CHARGER",
        "CHP",
        "BOILER",
        "SOLAR_THERMAL",
    }
)


class _SimulationLike(Protocol):
    """Structural contract for simulation records read by CounterfactualService."""

    status: SimulationStatus
    algorithm_used: str | None
    horizon_hours: int
    pv_factor: float
    power_contract_kw: float | None
    dispatch: dict[str, Any] | None
    kpis: dict[str, Any] | None
    forecast_data: dict[str, Any] | None
    solve_time_s: float | None


def _require_finite_float(value: object, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{field_name} must be a finite number")
    return numeric


def _require_finite_series(
    values: object,
    field_name: str,
    *,
    allow_negative: bool = False,
) -> list[float]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{field_name} must be a sequence of numbers")
    result: list[float] = []
    for index, raw_value in enumerate(values):
        numeric = _require_finite_float(raw_value, f"{field_name}[{index}]")
        if not allow_negative and numeric < 0.0:
            raise ValueError(f"{field_name}[{index}] must be non-negative")
        result.append(numeric)
    return result


def _pad_or_truncate(
    values: Sequence[float],
    target_len: int,
    *,
    default_fill: float,
    pad_with_last: bool = False,
) -> list[float]:
    if target_len <= 0:
        raise ValueError("target_len must be positive")
    if len(values) == 0:
        return [default_fill] * target_len
    if len(values) < target_len:
        fill_value = values[-1] if pad_with_last else default_fill
        return list(values) + [fill_value] * (target_len - len(values))
    return list(values[:target_len])


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _resolve_algorithm(algorithm_name: str) -> OptimizationAlgorithm:
    """Resolve an optimization algorithm from the registry with explicit fallback."""
    try:
        return registry.get(algorithm_name)
    except KeyError:
        registry.auto_discover()
        try:
            return registry.get(algorithm_name)
        except KeyError:
            logger.warning(
                "Algorithm '%s' is not registered after auto-discovery; "
                "falling back to rule_based",
                algorithm_name,
            )
            return RuleBasedAlgorithm()


# simulation_runner persists one HourlyDispatch dict per hour; map its fields
# to the per-series keys _reconstruct_solution reads.
_DISPATCH_ROW_FIELDS: dict[str, str] = {
    "pv": "pv_kw",
    "grid_import": "grid_import_kw",
    "grid_export": "grid_export_kw",
    "battery_charge": "battery_charge_kw",
    "battery_discharge": "battery_discharge_kw",
    "soc": "battery_soc",
}


def _dispatch_rows_to_series(rows: Sequence[Any]) -> dict[str, list[Any]]:
    for idx, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(f"dispatch[{idx}] must be a mapping")
    return {
        key: [row.get(field, 0.0) for row in rows]
        for key, field in _DISPATCH_ROW_FIELDS.items()
    }


def _validate_finite_deltas(deltas: Mapping[str, Any]) -> dict[str, float]:
    sanitized: dict[str, float] = {}
    for key, raw_value in deltas.items():
        sanitized[str(key)] = _require_finite_float(raw_value, f"deltas.{key}")
    return sanitized


class CounterfactualService:
    """Service for generating and managing counterfactual analyses."""

    def __init__(self, db: AsyncSession) -> None:
        """Initialize service with database session.

        Args:
            db: SQLAlchemy async session
        """
        self.db = db

    async def generate_counterfactual(
        self,
        simulation_id: int,
        parameter: str,
        value: float,
        ev_load_profile: list[float] | None = None,
    ) -> dict[str, Any]:
        """Generate a counterfactual what-if scenario.

        Args:
            simulation_id: ID of base simulation
            parameter: Parameter to modify (battery_capacity, pv_capacity, etc.)
            value: New value for the parameter
            ev_load_profile: Optional EV load profile for ev_charging_shift

        Returns:
            Counterfactual result dictionary with deltas

        Raises:
            ValueError: If simulation not found, parameter unsupported, or inputs invalid
        """
        validated_value = _require_finite_float(value, "value")

        # Load simulation from database
        simulation = await get_simulation(self.db, simulation_id)
        if simulation is None:
            raise ValueError(f"Simulation {simulation_id} not found")

        status_value = (
            simulation.status.value
            if hasattr(simulation.status, "value")
            else str(simulation.status)
        )
        if status_value != "COMPLETED":
            raise ValueError(
                f"Simulation {simulation_id} is not completed "
                f"(status: {simulation.status})"
            )

        if (
            not simulation.dispatch
            or not simulation.kpis
            or not simulation.forecast_data
        ):
            raise ValueError(
                f"Simulation {simulation_id} missing required data "
                "(dispatch/kpis/forecast)"
            )

        # Reconstruct ProblemInputs and Solution from stored simulation
        base_inputs = self._reconstruct_problem_inputs(simulation)
        base_solution = self._reconstruct_solution(simulation)

        generator = CounterfactualGenerator(base_inputs, base_solution)
        algorithm_name = simulation.algorithm_used or "rule_based"
        algorithm = _resolve_algorithm(algorithm_name)

        def solver_fn(inputs: ProblemInputs) -> Solution:
            return algorithm.solve(inputs)

        # Generate counterfactual based on parameter type
        if parameter == "battery_capacity":
            result = generator.generate_battery_capacity_variant(
                validated_value, solver_fn
            )
        elif parameter == "pv_capacity":
            result = generator.generate_pv_capacity_variant(validated_value, solver_fn)
        elif parameter == "ev_charging_shift":
            if not ev_load_profile:
                raise ValueError(
                    "ev_load_profile required for ev_charging_shift parameter"
                )
            if not validated_value.is_integer():
                raise ValueError(
                    "shift value for ev_charging_shift must be an integer number of hours"
                )
            validated_ev_profile = _require_finite_series(
                ev_load_profile, "ev_load_profile", allow_negative=False
            )
            result = generator.generate_ev_charging_shift_variant(
                int(validated_value), validated_ev_profile, solver_fn
            )
        elif parameter == "price_threshold":
            result = generator.generate_price_threshold_variant(
                validated_value, solver_fn
            )
        else:
            raise ValueError(
                f"Unknown parameter: {parameter}. "
                "Supported: battery_capacity, pv_capacity, "
                "ev_charging_shift, price_threshold"
            )

        # Validate finite outputs and build defensive copies before persisting
        cf_solution: Solution = result["counterfactual_solution"]
        base_cost = _require_finite_float(
            base_solution.kpis.total_cost_eur, "base_cost"
        )
        counterfactual_cost = _require_finite_float(
            cf_solution.kpis.total_cost_eur, "counterfactual_cost"
        )
        base_value = _require_finite_float(result["base_value"], "base_value")
        counterfactual_value = _require_finite_float(
            result["counterfactual_value"], "counterfactual_value"
        )
        deltas = _validate_finite_deltas(result["deltas"])
        raw_metadata = result.get("metadata", {})
        metadata: dict[str, Any] = (
            copy.deepcopy(dict(raw_metadata))
            if isinstance(raw_metadata, Mapping)
            else {}
        )

        # Store counterfactual in database
        await create_counterfactual(
            self.db,
            simulation_id=simulation_id,
            original_params={parameter: base_value},
            counterfactual_params={parameter: counterfactual_value},
            original_cost=base_cost,
            counterfactual_cost=counterfactual_cost,
            kpi_deltas=dict(deltas),
        )

        return {
            "simulation_id": simulation_id,
            "parameter": parameter,
            "base_value": base_value,
            "counterfactual_value": counterfactual_value,
            "deltas": dict(deltas),
            "metadata": metadata,
        }

    def _reconstruct_problem_inputs(
        self,
        simulation: _SimulationLike,
    ) -> ProblemInputs:
        """Reconstruct ProblemInputs from a stored simulation.

        Uses simulation.forecast_data to rebuild demand/PV forecasts and tariffs.
        Uses simulation for horizon and grid limit info.
        """
        raw_forecast_data = simulation.forecast_data
        if raw_forecast_data is None:
            forecast_data: Mapping[str, Any] = {}
        elif isinstance(raw_forecast_data, Mapping):
            forecast_data = raw_forecast_data
        else:
            raise ValueError("Simulation forecast_data must be a mapping")

        raw_demand = forecast_data.get("demand", [])
        demand_forecast = (
            []
            if raw_demand is None
            else _require_finite_series(
                raw_demand, "forecast_data.demand", allow_negative=False
            )
        )
        if not demand_forecast and simulation.horizon_hours is None:
            raise ValueError("Simulation forecast_data missing non-empty demand series")
        stored_dispatch: object = simulation.dispatch
        if not demand_forecast and isinstance(stored_dispatch, list):
            # Runner output saved before problem inputs were persisted: re-solving
            # with zero demand and default assets would invent the savings.
            raise ValueError(
                "Simulation predates stored problem inputs; re-run it to generate "
                "counterfactuals"
            )

        raw_pv = forecast_data.get("pv", [])
        pv_forecast_raw = (
            []
            if raw_pv is None
            else _require_finite_series(
                raw_pv, "forecast_data.pv", allow_negative=False
            )
        )

        raw_horizon = (
            simulation.horizon_hours
            if simulation.horizon_hours is not None
            else len(demand_forecast)
        )
        if (
            isinstance(raw_horizon, bool)
            or not isinstance(raw_horizon, int)
            or not (1 <= raw_horizon <= _MAX_HORIZON_HOURS)
        ):
            raise ValueError(
                f"horizon_hours must be an integer between 1 and {_MAX_HORIZON_HOURS}"
            )
        horizon_hours = raw_horizon

        demand_forecast = _pad_or_truncate(
            demand_forecast,
            horizon_hours,
            default_fill=0.0,
            pad_with_last=False,
        )
        pv_forecast_p50 = _pad_or_truncate(
            pv_forecast_raw,
            horizon_hours,
            default_fill=0.0,
            pad_with_last=False,
        )

        # Apply PV scaling factor (preserve explicit 0.0)
        pv_factor = (
            1.0
            if simulation.pv_factor is None
            else _require_finite_float(simulation.pv_factor, "pv_factor")
        )
        if pv_factor < 0.0:
            raise ValueError("pv_factor must be non-negative")
        pv_forecast_p50 = [
            _require_finite_float(v * pv_factor, f"pv_forecast_p50[{idx}]")
            for idx, v in enumerate(pv_forecast_p50)
        ]

        # Extract tariffs from forecast_data or use safe defaults
        raw_tariffs = forecast_data.get("tariffs")
        tariff_data: Mapping[str, Any] = (
            raw_tariffs if isinstance(raw_tariffs, Mapping) else {}
        )
        raw_import = tariff_data.get("import_prices")
        raw_export = tariff_data.get("export_prices")
        import_series = (
            []
            if raw_import is None
            else _require_finite_series(
                raw_import, "tariffs.import_prices", allow_negative=True
            )
        )
        export_series = (
            []
            if raw_export is None
            else _require_finite_series(
                raw_export, "tariffs.export_prices", allow_negative=True
            )
        )
        import_prices = _pad_or_truncate(
            import_series,
            horizon_hours,
            default_fill=_DEFAULT_IMPORT_PRICE_EUR_KWH,
            pad_with_last=True,
        )
        export_prices = _pad_or_truncate(
            export_series,
            horizon_hours,
            default_fill=_DEFAULT_EXPORT_PRICE_EUR_KWH,
            pad_with_last=True,
        )

        # Reconstruct assets from forecast_data or use default battery
        raw_assets = forecast_data.get("assets", [])
        if raw_assets is None:
            assets_data: Sequence[Any] = []
        elif isinstance(raw_assets, Sequence) and not isinstance(
            raw_assets, (str, bytes)
        ):
            assets_data = raw_assets
        else:
            raise ValueError("forecast_data.assets must be a sequence")

        assets: list[AssetSpec] = []
        for idx, asset_data in enumerate(assets_data):
            if not isinstance(asset_data, Mapping):
                raise ValueError(f"forecast_data.assets[{idx}] must be a mapping")
            raw_asset_type = str(asset_data.get("asset_type", "BATTERY"))
            if raw_asset_type not in _VALID_ASSET_TYPES:
                raise ValueError(
                    f"Unsupported asset_type '{raw_asset_type}' at assets[{idx}]"
                )
            asset_type = cast(AssetTypeStr, raw_asset_type)
            raw_asset_id = asset_data.get("asset_id", 0)
            if isinstance(raw_asset_id, bool) or not isinstance(raw_asset_id, int):
                raise ValueError(f"assets[{idx}].asset_id must be an integer")
            capacity_kw = _require_finite_float(
                asset_data.get("capacity_kw", 5.0), f"assets[{idx}].capacity_kw"
            )
            if capacity_kw <= 0.0:
                raise ValueError(f"assets[{idx}].capacity_kw must be positive")
            raw_cap_kwh = asset_data.get("capacity_kwh")
            capacity_kwh: float | None = None
            if raw_cap_kwh is not None:
                capacity_kwh = _require_finite_float(
                    raw_cap_kwh, f"assets[{idx}].capacity_kwh"
                )
                if capacity_kwh < 0.0:
                    raise ValueError(f"assets[{idx}].capacity_kwh must be non-negative")
            soc_min = _require_finite_float(
                asset_data.get("soc_min", 0.1), f"assets[{idx}].soc_min"
            )
            soc_max = _require_finite_float(
                asset_data.get("soc_max", 0.9), f"assets[{idx}].soc_max"
            )
            if not (0.0 <= soc_min <= soc_max <= 1.0):
                raise ValueError(
                    f"assets[{idx}] SoC limits must satisfy 0.0 <= soc_min <= soc_max <= 1.0"
                )
            charge_eff = _require_finite_float(
                asset_data.get("charge_efficiency", 0.95),
                f"assets[{idx}].charge_efficiency",
            )
            discharge_eff = _require_finite_float(
                asset_data.get("discharge_efficiency", 0.95),
                f"assets[{idx}].discharge_efficiency",
            )
            if not (0.0 < charge_eff <= 1.0) or not (0.0 < discharge_eff <= 1.0):
                raise ValueError(
                    f"assets[{idx}] efficiencies must be within (0.0, 1.0]"
                )
            assets.append(
                AssetSpec(
                    asset_id=raw_asset_id,
                    asset_type=asset_type,
                    capacity_kw=capacity_kw,
                    capacity_kwh=capacity_kwh,
                    soc_min=soc_min,
                    soc_max=soc_max,
                    charge_efficiency=charge_eff,
                    discharge_efficiency=discharge_eff,
                )
            )

        if not assets:
            assets = [
                AssetSpec(
                    asset_id=0,
                    asset_type="BATTERY",
                    capacity_kw=5.0,
                    capacity_kwh=10.0,
                    charge_efficiency=0.95,
                    discharge_efficiency=0.95,
                )
            ]

        grid_limit_kw = (
            _DEFAULT_GRID_LIMIT_KW
            if simulation.power_contract_kw is None
            else _require_finite_float(
                simulation.power_contract_kw, "power_contract_kw"
            )
        )
        if grid_limit_kw <= 0.0:
            raise ValueError("power_contract_kw must be positive")

        return ProblemInputs(
            environment_id=0,
            horizon_hours=horizon_hours,
            pv_forecast_p50=pv_forecast_p50,
            demand_forecast=demand_forecast,
            assets=assets,
            tariffs=TariffSchedule(
                import_prices=import_prices,
                export_prices=export_prices,
            ),
            grid_limit_kw=grid_limit_kw,
        )

    def _reconstruct_solution(self, simulation: _SimulationLike) -> Solution:
        """Reconstruct Solution from a stored simulation.

        Rebuilds the HourlyDispatch and KPIs from
        simulation.dispatch and simulation.kpis.
        """
        # Typed as a mapping on the model, but simulation_runner stores a list
        # of HourlyDispatch rows; legacy rows use per-series keys.
        raw_dispatch: object = simulation.dispatch
        dispatch_data: Mapping[str, Any]
        if raw_dispatch is None:
            dispatch_data = {}
        elif isinstance(raw_dispatch, Mapping):
            dispatch_data = raw_dispatch
        elif isinstance(raw_dispatch, Sequence) and not isinstance(
            raw_dispatch, (str, bytes)
        ):
            dispatch_data = _dispatch_rows_to_series(raw_dispatch)
        else:
            raise ValueError("Simulation dispatch must be a mapping or a list of rows")

        def _extract_series(key: str) -> list[float]:
            raw = dispatch_data.get(key, [])
            if raw is None:
                return []
            return _require_finite_series(raw, f"dispatch.{key}", allow_negative=False)

        demand_values = _extract_series("demand")
        pv_values = _extract_series("pv")
        grid_import = _extract_series("grid_import")
        grid_export = _extract_series("grid_export")
        battery_charge = _extract_series("battery_charge")
        battery_discharge = _extract_series("battery_discharge")
        soc_values = _extract_series("soc")

        hour_count = max(
            len(demand_values),
            len(pv_values),
            len(grid_import),
            len(grid_export),
            len(battery_charge),
            len(battery_discharge),
            len(soc_values),
            1,
        )

        pv_values = _pad_or_truncate(pv_values, hour_count, default_fill=0.0)
        grid_import = _pad_or_truncate(grid_import, hour_count, default_fill=0.0)
        grid_export = _pad_or_truncate(grid_export, hour_count, default_fill=0.0)
        battery_charge = _pad_or_truncate(battery_charge, hour_count, default_fill=0.0)
        battery_discharge = _pad_or_truncate(
            battery_discharge, hour_count, default_fill=0.0
        )
        soc_values = _pad_or_truncate(soc_values, hour_count, default_fill=0.0)

        dispatch = [
            HourlyDispatch(
                hour=h,
                pv_kw=pv_values[h],
                battery_charge_kw=battery_charge[h],
                battery_discharge_kw=battery_discharge[h],
                grid_import_kw=grid_import[h],
                grid_export_kw=grid_export[h],
                battery_soc=soc_values[h],
            )
            for h in range(hour_count)
        ]

        raw_kpis = simulation.kpis
        if raw_kpis is not None and not isinstance(raw_kpis, Mapping):
            raise ValueError("Simulation kpis must be a mapping")
        kpis_data: Mapping[str, Any] = raw_kpis or {}

        def _kpi_float(
            key: str,
            default: float,
            *,
            allow_negative: bool = False,
        ) -> float:
            raw_val = kpis_data.get(key)
            if raw_val is None:
                return default
            numeric = _require_finite_float(raw_val, f"kpis.{key}")
            if not allow_negative and numeric < 0.0:
                raise ValueError(f"kpis.{key} must be non-negative")
            return numeric

        fallback_cost = _kpi_float("grid_import_kwh", 0.0, allow_negative=True)
        total_cost_eur = _kpi_float(
            "total_cost_eur", fallback_cost, allow_negative=True
        )
        grid_import_kwh = _kpi_float("grid_import_kwh", float(sum(grid_import)))
        grid_export_kwh = _kpi_float("grid_export_kwh", float(sum(grid_export)))
        self_consumption_pct = _clamp(
            _kpi_float("self_consumption_pct", 0.0), 0.0, 100.0
        )
        self_sufficiency_pct = _clamp(
            _kpi_float("self_sufficiency_pct", 0.0), 0.0, 100.0
        )
        peak_import_kw = _kpi_float(
            "peak_import_kw", float(max(grid_import, default=0.0))
        )

        kpis = KPIs(
            total_cost_eur=total_cost_eur,
            grid_import_kwh=grid_import_kwh,
            grid_export_kwh=grid_export_kwh,
            self_consumption_pct=self_consumption_pct,
            self_sufficiency_pct=self_sufficiency_pct,
            peak_import_kw=peak_import_kw,
        )

        solve_time_s = (
            0.0
            if simulation.solve_time_s is None
            else _require_finite_float(simulation.solve_time_s, "solve_time_s")
        )
        if solve_time_s < 0.0:
            raise ValueError("solve_time_s must be non-negative")

        return Solution(
            algorithm=simulation.algorithm_used or "unknown",
            status="optimal",
            dispatch=dispatch,
            kpis=kpis,
            solve_time_s=solve_time_s,
        )

    async def list_counterfactuals(
        self,
        simulation_id: int,
    ) -> list[CounterfactualResponse]:
        """List all counterfactuals for a simulation.

        Args:
            simulation_id: Simulation ID

        Returns:
            List of counterfactual responses
        """
        counterfactuals = await get_counterfactuals_by_simulation(
            self.db,
            simulation_id,
        )

        return [
            CounterfactualResponse(
                id=cf.id,
                simulation_id=cf.simulation_id,
                original_params=copy.deepcopy(cf.original_params),
                counterfactual_params=copy.deepcopy(cf.counterfactual_params),
                original_cost=cf.original_cost,
                counterfactual_cost=cf.counterfactual_cost,
                cost_delta=cf.cost_delta,
                cost_delta_pct=cf.cost_delta_pct,
                kpi_deltas=(
                    copy.deepcopy(cf.kpi_deltas) if cf.kpi_deltas is not None else None
                ),
                created_at=cf.created_at,
            )
            for cf in counterfactuals
        ]
