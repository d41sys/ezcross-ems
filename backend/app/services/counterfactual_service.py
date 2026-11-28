"""Counterfactual service for database-backed what-if analysis.

Phase 2: Service layer that connects counterfactual generator with database operations.

Responsibilities:
- Load simulation data from database
- Call counterfactual generator
- Store counterfactual results
- Return formatted responses
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.explanation_repository import (
    create_counterfactual,
    get_counterfactuals_by_simulation,
)
from app.repositories.simulation import get_simulation
from app.schemas.explanation import CounterfactualResponse
from app.services.optimization.counterfactual import CounterfactualGenerator
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    KPIs,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

logger = logging.getLogger(__name__)


class CounterfactualService:
    """Service for generating and managing counterfactual analyses."""

    def __init__(self, db: AsyncSession):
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
            ValueError: If simulation not found or parameter unsupported
        """
        # Load simulation from database
        simulation = await get_simulation(self.db, simulation_id)
        if not simulation:
            raise ValueError(f"Simulation {simulation_id} not found")

        if simulation.status.value != "COMPLETED":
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
                f"(dispatch/kpis/forecast)"
            )

        # Reconstruct ProblemInputs from simulation.forecast_data
        base_inputs = self._reconstruct_problem_inputs(simulation)

        # Reconstruct Solution from simulation.dispatch and simulation.kpis
        base_solution = self._reconstruct_solution(simulation)

        # Initialize counterfactual generator
        generator = CounterfactualGenerator(base_inputs, base_solution)

        # Get algorithm solver
        from app.services.optimization.registry import registry

        algorithm_name = simulation.algorithm_used or "rule_based"

        # Ensure algorithm modules are registered
        try:
            algorithm = registry.get(algorithm_name)
        except KeyError:
            # Auto-register algorithms by importing their modules
            try:
                from app.services.optimization.algorithms import (
                    milp,  # noqa: F401
                    mpc,  # noqa: F401
                    rule_based,  # noqa: F401
                )
            except ImportError:
                pass

            try:
                algorithm = registry.get(algorithm_name)
            except KeyError:
                # Last resort: instantiate rule_based directly
                from app.services.optimization.algorithms.rule_based import (
                    RuleBasedAlgorithm,
                )

                algorithm = RuleBasedAlgorithm()

        # Define solver function
        def solver_fn(inputs: ProblemInputs) -> Solution:
            return algorithm.solve(inputs)

        # Generate counterfactual based on parameter type
        if parameter == "battery_capacity":
            result = generator.generate_battery_capacity_variant(value, solver_fn)
        elif parameter == "pv_capacity":
            result = generator.generate_pv_capacity_variant(value, solver_fn)
        elif parameter == "ev_charging_shift":
            if not ev_load_profile:
                raise ValueError(
                    "ev_load_profile required for ev_charging_shift parameter"
                )
            result = generator.generate_ev_charging_shift_variant(
                int(value), ev_load_profile, solver_fn
            )
        elif parameter == "price_threshold":
            result = generator.generate_price_threshold_variant(value, solver_fn)
        else:
            raise ValueError(
                f"Unknown parameter: {parameter}. "
                "Supported: battery_capacity, pv_capacity, "
                "ev_charging_shift, price_threshold"
            )

        # Store counterfactual in database
        cf_solution = result["counterfactual_solution"]
        await create_counterfactual(
            self.db,
            simulation_id=simulation_id,
            original_params={parameter: result["base_value"]},
            counterfactual_params={parameter: result["counterfactual_value"]},
            original_cost=base_solution.kpis.total_cost_eur,
            counterfactual_cost=cf_solution.kpis.total_cost_eur,
            kpi_deltas=result["deltas"],
        )

        return {
            "simulation_id": simulation_id,
            "parameter": parameter,
            "base_value": result["base_value"],
            "counterfactual_value": result["counterfactual_value"],
            "deltas": result["deltas"],
            "metadata": result.get("metadata", {}),
        }

    def _reconstruct_problem_inputs(self, simulation: Any) -> ProblemInputs:
        """Reconstruct ProblemInputs from a stored simulation.

        Uses simulation.forecast_data to rebuild demand/PV forecasts and tariffs.
        Uses simulation for horizon and grid limit info.
        """
        forecast_data = simulation.forecast_data or {}

        # Extract demand and PV from forecast_data
        demand_forecast = forecast_data.get("demand", [])
        pv_forecast_p50 = forecast_data.get("pv", [])
        horizon_hours = simulation.horizon_hours or len(demand_forecast)

        # Truncate to horizon if needed
        if len(demand_forecast) > horizon_hours:
            demand_forecast = demand_forecast[:horizon_hours]
        if len(pv_forecast_p50) > horizon_hours:
            pv_forecast_p50 = pv_forecast_p50[:horizon_hours]

        # Apply factors
        pv_factor = simulation.pv_factor if simulation.pv_factor else 1.0
        pv_forecast_p50 = [v * pv_factor for v in pv_forecast_p50]

        # Extract tariffs from forecast_data or use defaults
        tariff_data = forecast_data.get("tariffs", {})
        import_prices = tariff_data.get("import_prices", [0.25] * horizon_hours)
        export_prices = tariff_data.get("export_prices", [0.10] * horizon_hours)

        # Pad/truncate tariff arrays to match horizon
        if len(import_prices) < horizon_hours:
            import_prices = import_prices + [import_prices[-1]] * (
                horizon_hours - len(import_prices)
            )
        if len(export_prices) < horizon_hours:
            export_prices = export_prices + [export_prices[-1]] * (
                horizon_hours - len(export_prices)
            )
        import_prices = import_prices[:horizon_hours]
        export_prices = export_prices[:horizon_hours]

        # Reconstruct assets from forecast_data or use defaults
        assets_data = forecast_data.get("assets", [])
        assets = []
        for asset_data in assets_data:
            assets.append(
                AssetSpec(
                    asset_id=asset_data.get("asset_id", 0),
                    asset_type=asset_data.get("asset_type", "BATTERY"),
                    capacity_kw=asset_data.get("capacity_kw", 5.0),
                    capacity_kwh=asset_data.get("capacity_kwh"),
                    soc_min=asset_data.get("soc_min", 0.1),
                    soc_max=asset_data.get("soc_max", 0.9),
                    charge_efficiency=asset_data.get("charge_efficiency", 0.95),
                    discharge_efficiency=asset_data.get("discharge_efficiency", 0.95),
                )
            )

        # Ensure at least one asset exists
        if not assets:
            from app.services.optimization.schemas import AssetSpec as _AssetSpec

            assets = [
                _AssetSpec(
                    asset_id=0,
                    asset_type="BATTERY",
                    capacity_kw=5.0,
                    capacity_kwh=10.0,
                    charge_efficiency=0.95,
                    discharge_efficiency=0.95,
                )
            ]

        return ProblemInputs(
            environment_id=0,  # Not used in counterfactual generation
            horizon_hours=horizon_hours,
            pv_forecast_p50=pv_forecast_p50,
            demand_forecast=demand_forecast,
            assets=assets,
            tariffs=TariffSchedule(
                import_prices=import_prices,
                export_prices=export_prices,
            ),
            grid_limit_kw=simulation.power_contract_kw or 100.0,
        )

    def _reconstruct_solution(self, simulation: Any) -> Solution:
        """Reconstruct Solution from a stored simulation.

        Rebuilds the HourlyDispatch and KPIs from
        simulation.dispatch and simulation.kpis.
        """
        # Rebuild hourly dispatch
        dispatch_data = simulation.dispatch or {}
        demand_values = dispatch_data.get("demand", [])
        pv_values = dispatch_data.get("pv", [])
        grid_import = dispatch_data.get("grid_import", [])
        grid_export = dispatch_data.get("grid_export", [])
        battery_charge = dispatch_data.get("battery_charge", [])
        battery_discharge = dispatch_data.get("battery_discharge", [])
        soc_values = dispatch_data.get("soc", [])

        # Determine hour count from available data
        hour_count = max(
            len(demand_values),
            len(pv_values),
            len(grid_import),
            len(grid_export),
            len(battery_charge),
            len(battery_discharge),
            len(soc_values),
            1,  # at least 1 hour
        )

        # Pad missing arrays with zeros
        def _pad(arr: list[float], target_len: int) -> list[float]:
            if len(arr) < target_len:
                return arr + [0.0] * (target_len - len(arr))
            return arr[:target_len]

        demand_values = _pad(demand_values, hour_count)
        pv_values = _pad(pv_values, hour_count)
        grid_import = _pad(grid_import, hour_count)
        grid_export = _pad(grid_export, hour_count)
        battery_charge = _pad(battery_charge, hour_count)
        battery_discharge = _pad(battery_discharge, hour_count)
        soc_values = _pad(soc_values, hour_count)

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

        # Rebuild KPIs from simulation.kpis
        kpis_data = simulation.kpis or {}
        kpis = KPIs(
            total_cost_eur=kpis_data.get(
                "total_cost_eur", kpis_data.get("import_kwh", 0.0)
            ),
            grid_import_kwh=kpis_data.get("import_kwh", sum(grid_import)),
            grid_export_kwh=kpis_data.get("export_kwh", sum(grid_export)),
            self_consumption_pct=kpis_data.get("self_cons_pct", 0.0),
            self_sufficiency_pct=kpis_data.get("self_suff_pct", 0.0),
            peak_import_kw=kpis_data.get(
                "peak_kw", max(grid_import) if grid_import else 0.0
            ),
        )

        return Solution(
            algorithm=simulation.algorithm_used or "unknown",
            status="optimal",
            dispatch=dispatch,
            kpis=kpis,
            solve_time_s=simulation.solve_time_s or 0.0,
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
        # Load counterfactuals from database
        counterfactuals = await get_counterfactuals_by_simulation(
            self.db,
            simulation_id,
        )

        # Convert to response models
        return [
            CounterfactualResponse(
                id=cf.id,
                simulation_id=cf.simulation_id,
                original_params=cf.original_params,
                counterfactual_params=cf.counterfactual_params,
                original_cost=cf.original_cost,
                counterfactual_cost=cf.counterfactual_cost,
                cost_delta=cf.cost_delta,
                cost_delta_pct=cf.cost_delta_pct,
                kpi_deltas=cf.kpi_deltas,
                created_at=cf.created_at,
            )
            for cf in counterfactuals
        ]
