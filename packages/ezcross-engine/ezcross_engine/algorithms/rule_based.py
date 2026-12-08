"""Rule-based greedy dispatch algorithm."""

from __future__ import annotations

import time
from typing import cast

import xarray as xr

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.controllers import BuildingControllerInputs, run_building_controller
from ezcross_engine.data import ForecastBundle
from ezcross_engine.district import District
from ezcross_engine.results import AlgorithmMetadata, KPIs, OptimisationStatus, Solution
from ezcross_engine.scenario import Scenario

# Demand above this (kW) left uncovered by battery + grid import makes the dispatch infeasible.
_UNSERVED_TOLERANCE_KW = 1e-6


def _coerce_scenario(
    district_or_scenario: District | Scenario,
    forecast: ForecastBundle | None,
) -> Scenario:
    if isinstance(district_or_scenario, Scenario):
        return district_or_scenario
    if forecast is None:
        raise TypeError("forecast is required when solve() is called with a District")
    return Scenario(
        name=district_or_scenario.name,
        district=district_or_scenario,
        forecasts=forecast,
        horizon_hours=forecast.horizon_hours,
        runtime_cadence_minutes=forecast.demand.cadence_minutes,
    )


class RuleBasedDispatch(OptimizationAlgorithm):
    """Greedy dispatch with optional thermal-controller chaining."""

    def __init__(self, export_price_floor: float = 0.0) -> None:
        self._export_price_floor = export_price_floor

    @property
    def name(self) -> str:
        return "rule_based"

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        scenario = _coerce_scenario(district, forecast)
        sliced = scenario.slice_forecasts()
        building = scenario.district.buildings[0]
        t0 = time.perf_counter()

        hvac_kw = tuple(0.0 for _ in sliced.demand.values)
        heating_output_kw = tuple(0.0 for _ in sliced.demand.values)
        cooling_output_kw = tuple(0.0 for _ in sliced.demand.values)
        indoor_temperature = tuple(float("nan") for _ in sliced.demand.values)
        if building.controller_config is not None:
            controller = run_building_controller(
                BuildingControllerInputs(
                    config=building.controller_config,
                    demand=sliced.demand,
                    pv_generation=sliced.pv,
                    price=sliced.price,
                    carbon_intensity=sliced.carbon,
                    outdoor_temperature=sliced.outdoor_temperature,
                    runtime_cadence_minutes=scenario.runtime_cadence_minutes,
                )
            )
            heating_output_kw = tuple(step.heating_output_kw for step in controller.series)
            cooling_output_kw = tuple(step.cooling_output_kw for step in controller.series)
            indoor_temperature = tuple(
                cast(float, step.indoor_temperature_c) for step in controller.series
            )
            hvac_kw = tuple(h + c for h, c in zip(heating_output_kw, cooling_output_kw))

        demand_values = tuple(
            base + extra for base, extra in zip(sliced.demand.values, hvac_kw)
        )
        timestamps = sliced.demand.timestamps
        battery = building.battery
        dt_hours = sliced.demand.cadence_minutes / 60.0

        grid_import: list[float] = []
        grid_export: list[float] = []
        battery_charge: list[float] = []
        battery_discharge: list[float] = []
        soc_values: list[float] = []
        curtailed: list[float] = []
        unserved: list[float] = []

        if battery is not None:
            soc = battery.capacity_kwh * battery.soc_initial
            soc_min_kwh = battery.capacity_kwh * battery.soc_min
            soc_max_kwh = battery.capacity_kwh * battery.soc_max
        else:
            soc = 0.0
            soc_min_kwh = 0.0
            soc_max_kwh = 0.0

        for demand_kw, pv_kw in zip(demand_values, sliced.pv.values):
            charge_kw = 0.0
            discharge_kw = 0.0
            curtailed_kw = 0.0
            net_after_pv = demand_kw - pv_kw

            if battery is not None and net_after_pv < 0.0:
                charge_room_kw = max(
                    0.0, (soc_max_kwh - soc) / (dt_hours * battery.charge_efficiency)
                )
                charge_kw = min(-net_after_pv, charge_room_kw, battery.max_charge_kw)
                soc += charge_kw * dt_hours * battery.charge_efficiency
                remaining_surplus = -net_after_pv - charge_kw
                export_kw = min(remaining_surplus, scenario.district.grid_limit_kw)
                curtailed_kw = max(0.0, remaining_surplus - export_kw)
                import_kw = 0.0
            elif battery is not None:
                discharge_room_kw = max(
                    0.0, (soc - soc_min_kwh) * battery.discharge_efficiency / dt_hours
                )
                discharge_kw = min(
                    net_after_pv,
                    discharge_room_kw,
                    battery.max_discharge_kw,
                )
                soc -= discharge_kw * dt_hours / battery.discharge_efficiency
                import_kw = min(
                    max(0.0, net_after_pv - discharge_kw),
                    scenario.district.grid_limit_kw,
                )
                export_kw = 0.0
            else:
                import_kw = min(max(0.0, net_after_pv), scenario.district.grid_limit_kw)
                export_kw = min(max(0.0, -net_after_pv), scenario.district.grid_limit_kw)
                curtailed_kw = max(0.0, -net_after_pv - export_kw)

            # Demand the grid import limit and battery could not cover.
            unserved.append(max(0.0, net_after_pv - discharge_kw - import_kw))

            grid_import.append(import_kw)
            grid_export.append(export_kw)
            battery_charge.append(charge_kw)
            battery_discharge.append(discharge_kw)
            soc_values.append(soc)
            curtailed.append(curtailed_kw)

        price_values = (
            sliced.price.values if sliced.price is not None else tuple(0.1 for _ in timestamps)
        )
        export_values = (
            sliced.pricing_export.values
            if sliced.pricing_export is not None
            else tuple(0.05 for _ in timestamps)
        )
        carbon_values = (
            sliced.carbon.values if sliced.carbon is not None else tuple(0.0 for _ in timestamps)
        )

        total_import = sum(grid_import) * dt_hours
        total_export = sum(grid_export) * dt_hours
        total_pv = sum(sliced.pv.values) * dt_hours
        total_demand = sum(demand_values) * dt_hours
        total_curtailed = sum(curtailed) * dt_hours
        total_cost = sum(
            imp * p * dt_hours - exp * e * dt_hours
            for imp, exp, p, e in zip(grid_import, grid_export, price_values, export_values)
        )
        onsite_pv_used = max(0.0, total_pv - total_export - total_curtailed)
        peak_import = max(grid_import, default=0.0)
        co2 = sum(imp * c * dt_hours for imp, c in zip(grid_import, carbon_values))
        battery_throughput = sum(c + d for c, d in zip(battery_charge, battery_discharge)) * dt_hours
        bess_cycles = (
            battery_throughput / (2.0 * battery.capacity_kwh) if battery is not None else 0.0
        )
        bess_utilisation = (
            min(100.0, battery_throughput / battery.capacity_kwh * 100.0)
            if battery is not None and battery.capacity_kwh > 0
            else 0.0
        )
        no_storage_peak = max(
            (max(0.0, demand - pv) for demand, pv in zip(demand_values, sliced.pv.values)),
            default=0.0,
        )
        peak_reduction = (
            (no_storage_peak - peak_import) / no_storage_peak * 100.0
            if no_storage_peak > 0
            else 0.0
        )

        scalars = KPIs(
            total_cost_eur=total_cost,
            peak_import_kw=peak_import,
            grid_import_kwh=total_import,
            grid_export_kwh=total_export,
            pv_generation_kwh=total_pv,
            pv_curtailed_kwh=total_curtailed,
            self_consumption_pct=(
                min(100.0, onsite_pv_used / total_pv * 100.0) if total_pv > 0 else 0.0
            ),
            self_sufficiency_pct=(
                min(100.0, onsite_pv_used / total_demand * 100.0)
                if total_demand > 0
                else 0.0
            ),
            bess_cycles=bess_cycles,
            bess_utilisation_pct=bess_utilisation,
            co2_kg=co2,
            co2_reduction_kg=0.0,
            peak_reduction_pct=peak_reduction,
        ).model_dump()

        sequences = xr.Dataset(
            data_vars={
                "demand_kw": ("time", list(demand_values)),
                "pv_kw": ("time", list(sliced.pv.values)),
                "battery_charge_kw": ("time", battery_charge),
                "battery_discharge_kw": ("time", battery_discharge),
                "soc_kwh": ("time", soc_values),
                "curtailment_kw": ("time", curtailed),
                "heating_output_kw": ("time", list(heating_output_kw)),
                "cooling_output_kw": ("time", list(cooling_output_kw)),
                "indoor_temperature": ("time", list(indoor_temperature)),
                "grid_import_kw": ("time", grid_import),
                "grid_export_kw": ("time", grid_export),
                "unserved_kw": ("time", unserved),
            },
            coords={"time": list(timestamps)},
        )
        unserved_kwh = sum(unserved) * dt_hours
        unserved_steps = sum(1 for value in unserved if value > _UNSERVED_TOLERANCE_KW)
        return Solution(
            status=(
                OptimisationStatus.INFEASIBLE
                if unserved_steps
                else OptimisationStatus.FEASIBLE
            ),
            sequences=sequences,
            scalars=scalars,
            metadata=AlgorithmMetadata(
                name=self.name,
                description="Greedy self-consumption priority dispatch.",
                solver="none",
                supports_multi_building=False,
                supports_rl_step=True,
                requires_extras=(),
                extra_info={
                    "solve_time_s": round(time.perf_counter() - t0, 4),
                    "export_price_floor": self._export_price_floor,
                    "unserved_energy_kwh": unserved_kwh,
                    "unserved_steps": unserved_steps,
                    "peak_unserved_kw": max(unserved, default=0.0),
                },
            ),
        )

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(
            name=self.name,
            description="Greedy self-consumption priority dispatch. No lookahead.",
            solver="none",
            supports_multi_building=False,
            supports_rl_step=True,
            requires_extras=(),
        )
