"""Dependency-free RL-style battery dispatch algorithm."""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import xarray as xr

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.data import ForecastBundle
from ezcross_engine.district import District
from ezcross_engine.results import AlgorithmMetadata, KPIs, OptimisationStatus, Solution
from ezcross_engine.scenario import Scenario

if TYPE_CHECKING:
    from ezcross_engine.devices import Battery


@dataclass(frozen=True, slots=True)
class _Action:
    mode: str
    fraction: float


@dataclass(frozen=True, slots=True)
class _StepResult:
    soc: float
    charge_kw: float
    discharge_kw: float
    import_kw: float
    export_kw: float
    curtailed_kw: float
    throughput_kwh: float
    unmet_kw: float


@dataclass(frozen=True, slots=True)
class _Config:
    seed: int
    episodes: int
    peak_penalty: float
    throughput_penalty: float
    power_use_factor: float
    soc_initial: float | None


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


def _float_override(scenario: Scenario, key: str, default: float) -> float:
    value = scenario.overrides.get(key, default)
    return float(value)


def _config(scenario: Scenario) -> _Config:
    soc_value = scenario.overrides.get("soc_last")
    return _Config(
        seed=int(_float_override(scenario, "ai_seed", 42.0)),
        episodes=max(1, int(_float_override(scenario, "ai_episodes", 12.0))),
        peak_penalty=max(0.0, _float_override(scenario, "ai_peak_penalty", 0.05)),
        throughput_penalty=max(
            0.0, _float_override(scenario, "ai_throughput_penalty", 0.001)
        ),
        power_use_factor=max(
            0.0,
            min(1.0, _float_override(scenario, "power_use_factor", 1.0)),
        ),
        soc_initial=float(soc_value) if soc_value is not None else None,
    )


def _quantile_bins(values: tuple[float, ...]) -> tuple[float, float]:
    ordered = sorted(values)
    if not ordered:
        return (0.0, 0.0)
    low_index = min(len(ordered) - 1, max(0, int(len(ordered) * 0.33)))
    high_index = min(len(ordered) - 1, max(0, int(len(ordered) * 0.66)))
    return (ordered[low_index], ordered[high_index])


def _bucket(value: float, bounds: tuple[float, float]) -> int:
    if value <= bounds[0]:
        return 0
    if value <= bounds[1]:
        return 1
    return 2


def _soc_bucket(soc: float, battery: Battery) -> int:
    span = battery.capacity_kwh * (battery.soc_max - battery.soc_min)
    if span <= 0.0:
        return 0
    relative = (soc - battery.capacity_kwh * battery.soc_min) / span
    return max(0, min(4, int(relative * 5)))


def _state(
    hour: int,
    net_kw: float,
    price: float,
    soc: float,
    battery: Battery,
    net_bins: tuple[float, float],
    price_bins: tuple[float, float],
) -> tuple[int, int, int, int]:
    return (
        hour % 24,
        _bucket(net_kw, net_bins),
        _bucket(price, price_bins),
        _soc_bucket(soc, battery),
    )


def _actions() -> tuple[_Action, ...]:
    return (
        _Action("charge", 0.5),
        _Action("charge", 1.0),
        _Action("idle", 0.0),
        _Action("discharge", 0.5),
        _Action("discharge", 1.0),
    )


def _initial_soc(battery: Battery, config: _Config) -> float:
    fraction = battery.soc_initial if config.soc_initial is None else config.soc_initial
    if fraction > 1.0:
        fraction = fraction / 100.0
    fraction = max(battery.soc_min, min(battery.soc_max, fraction))
    return battery.capacity_kwh * fraction


def _simulate_step(
    *,
    demand_kw: float,
    pv_kw: float,
    action: _Action,
    soc: float,
    battery: Battery | None,
    grid_limit_kw: float,
    dt_hours: float,
    power_use_factor: float,
) -> _StepResult:
    if battery is None:
        net = demand_kw - pv_kw
        import_kw = min(max(0.0, net), grid_limit_kw)
        export_kw = min(max(0.0, -net), grid_limit_kw)
        unmet_kw = max(0.0, net - import_kw)
        curtailed_kw = max(0.0, -net - export_kw)
        return _StepResult(
            soc, 0.0, 0.0, import_kw, export_kw, curtailed_kw, 0.0, unmet_kw
        )

    charge_kw = 0.0
    discharge_kw = 0.0
    target_kw = action.fraction * power_use_factor
    if action.mode == "charge":
        room_kw = max(
            0.0,
            (battery.capacity_kwh * battery.soc_max - soc)
            / (dt_hours * battery.charge_efficiency),
        )
        charge_kw = min(
            target_kw * battery.max_charge_kw,
            battery.max_charge_kw,
            room_kw,
        )
        soc += charge_kw * dt_hours * battery.charge_efficiency
    elif action.mode == "discharge":
        available_kw = max(
            0.0,
            (soc - battery.capacity_kwh * battery.soc_min)
            * battery.discharge_efficiency
            / dt_hours,
        )
        discharge_kw = min(
            target_kw * battery.max_discharge_kw,
            battery.max_discharge_kw,
            available_kw,
        )
        soc -= discharge_kw * dt_hours / battery.discharge_efficiency

    soc = max(
        battery.capacity_kwh * battery.soc_min,
        min(battery.capacity_kwh * battery.soc_max, soc),
    )
    residual_kw = demand_kw - pv_kw + charge_kw - discharge_kw
    import_kw = min(max(0.0, residual_kw), grid_limit_kw)
    export_kw = min(max(0.0, -residual_kw), grid_limit_kw)
    unmet_kw = max(0.0, residual_kw - import_kw)
    curtailed_kw = max(0.0, -residual_kw - export_kw)
    throughput = (charge_kw + discharge_kw) * dt_hours
    return _StepResult(
        soc=soc,
        charge_kw=charge_kw,
        discharge_kw=discharge_kw,
        import_kw=import_kw,
        export_kw=export_kw,
        curtailed_kw=curtailed_kw,
        throughput_kwh=throughput,
        unmet_kw=unmet_kw,
    )


class SimpleAIDispatch(OptimizationAlgorithm):
    """Small tabular Q-learning battery dispatcher."""

    @property
    def name(self) -> str:
        return "ai_dispatch"

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        started_at = time.perf_counter()
        scenario = _coerce_scenario(district, forecast)
        sliced = scenario.slice_forecasts()
        battery = scenario.district.buildings[0].battery
        config = _config(scenario)
        dt_hours = sliced.demand.cadence_minutes / 60.0

        demand_values = tuple(float(v) for v in sliced.demand.values)
        pv_values = tuple(float(v) for v in sliced.pv.values)
        price_values = (
            tuple(float(v) for v in sliced.price.values)
            if sliced.price is not None
            else tuple(0.25 for _ in demand_values)
        )
        export_values = (
            tuple(float(v) for v in sliced.pricing_export.values)
            if sliced.pricing_export is not None
            else tuple(0.08 for _ in demand_values)
        )
        carbon_values = (
            tuple(float(v) for v in sliced.carbon.values)
            if sliced.carbon is not None
            else tuple(0.0 for _ in demand_values)
        )
        for name, values in (
            ("demand", demand_values),
            ("pv", pv_values),
            ("price", price_values),
            ("export price", export_values),
            ("carbon", carbon_values),
        ):
            if not all(math.isfinite(v) for v in values):
                raise ValueError(f"{name} forecast contains non-finite values")

        actions = self._learn_actions(
            demand_values=demand_values,
            pv_values=pv_values,
            price_values=price_values,
            export_values=export_values,
            battery=battery,
            grid_limit_kw=scenario.district.grid_limit_kw,
            dt_hours=dt_hours,
            config=config,
        )
        solution = self._build_solution(
            demand_values=demand_values,
            pv_values=pv_values,
            price_values=price_values,
            export_values=export_values,
            carbon_values=carbon_values,
            timestamps=sliced.demand.timestamps,
            battery=battery,
            grid_limit_kw=scenario.district.grid_limit_kw,
            dt_hours=dt_hours,
            config=config,
            actions=actions,
            solve_time_s=round(time.perf_counter() - started_at, 4),
        )
        if battery is None:
            return solution

        baseline = self._build_solution(
            demand_values=demand_values,
            pv_values=pv_values,
            price_values=price_values,
            export_values=export_values,
            carbon_values=carbon_values,
            timestamps=sliced.demand.timestamps,
            battery=None,
            grid_limit_kw=scenario.district.grid_limit_kw,
            dt_hours=dt_hours,
            config=config,
            actions=tuple(_Action("idle", 0.0) for _ in demand_values),
            solve_time_s=solution.solve_time_s,
        )
        if (
            solution.kpis.total_cost_eur > baseline.kpis.total_cost_eur
            or solution.kpis.peak_import_kw > baseline.kpis.peak_import_kw
        ):
            idle_storage = self._build_solution(
                demand_values=demand_values,
                pv_values=pv_values,
                price_values=price_values,
                export_values=export_values,
                carbon_values=carbon_values,
                timestamps=sliced.demand.timestamps,
                battery=battery,
                grid_limit_kw=scenario.district.grid_limit_kw,
                dt_hours=dt_hours,
                config=config,
                actions=tuple(_Action("idle", 0.0) for _ in demand_values),
                solve_time_s=solution.solve_time_s,
            )
            return idle_storage.model_copy(
                update={
                    "metadata": idle_storage.metadata.model_copy(
                        update={
                            "extra_info": {
                                **idle_storage.metadata.extra_info,
                                "baseline_guard_used": True,
                            }
                        }
                    )
                }
            )
        return solution

    def _learn_actions(
        self,
        *,
        demand_values: tuple[float, ...],
        pv_values: tuple[float, ...],
        price_values: tuple[float, ...],
        export_values: tuple[float, ...],
        battery: Battery | None,
        grid_limit_kw: float,
        dt_hours: float,
        config: _Config,
    ) -> tuple[_Action, ...]:
        if battery is None:
            return tuple(_Action("idle", 0.0) for _ in demand_values)

        rng = random.Random(config.seed)
        candidates = _actions()
        q_values: dict[tuple[int, int, int, int], list[float]] = {}
        net_values = tuple(d - p for d, p in zip(demand_values, pv_values, strict=True))
        net_bins = _quantile_bins(net_values)
        price_bins = _quantile_bins(price_values)
        alpha = 0.25
        gamma = 0.92

        for episode in range(config.episodes):
            soc = _initial_soc(battery, config)
            epsilon = 0.30 * (1.0 - episode / max(1, config.episodes))
            for hour, (demand_kw, pv_kw, price, export_price) in enumerate(
                zip(demand_values, pv_values, price_values, export_values, strict=True)
            ):
                state = _state(
                    hour, demand_kw - pv_kw, price, soc, battery, net_bins, price_bins
                )
                q_state = q_values.setdefault(state, [0.0 for _ in candidates])
                if rng.random() < epsilon:
                    action_index = rng.randrange(len(candidates))
                else:
                    action_index = max(range(len(candidates)), key=q_state.__getitem__)

                step = _simulate_step(
                    demand_kw=demand_kw,
                    pv_kw=pv_kw,
                    action=candidates[action_index],
                    soc=soc,
                    battery=battery,
                    grid_limit_kw=grid_limit_kw,
                    dt_hours=dt_hours,
                    power_use_factor=config.power_use_factor,
                )
                reward = (
                    -step.import_kw * price * dt_hours
                    + step.export_kw * export_price * dt_hours
                    - config.peak_penalty * step.import_kw * step.import_kw * dt_hours
                    - config.throughput_penalty * step.throughput_kwh
                    - 10.0 * step.unmet_kw
                )
                next_hour = min(hour + 1, len(demand_values) - 1)
                next_state = _state(
                    next_hour,
                    demand_values[next_hour] - pv_values[next_hour],
                    price_values[next_hour],
                    step.soc,
                    battery,
                    net_bins,
                    price_bins,
                )
                next_q = q_values.setdefault(next_state, [0.0 for _ in candidates])
                best_next = max(next_q)
                q_state[action_index] = (1.0 - alpha) * q_state[
                    action_index
                ] + alpha * (reward + gamma * best_next)
                soc = step.soc

        soc = _initial_soc(battery, config)
        learned: list[_Action] = []
        for hour, (demand_kw, pv_kw, price) in enumerate(
            zip(demand_values, pv_values, price_values, strict=True)
        ):
            state = _state(
                hour, demand_kw - pv_kw, price, soc, battery, net_bins, price_bins
            )
            q_state = q_values.get(state, [0.0 for _ in candidates])
            action = candidates[max(range(len(candidates)), key=q_state.__getitem__)]
            step = _simulate_step(
                demand_kw=demand_kw,
                pv_kw=pv_kw,
                action=action,
                soc=soc,
                battery=battery,
                grid_limit_kw=grid_limit_kw,
                dt_hours=dt_hours,
                power_use_factor=config.power_use_factor,
            )
            learned.append(action)
            soc = step.soc
        return tuple(learned)

    def _build_solution(
        self,
        *,
        demand_values: tuple[float, ...],
        pv_values: tuple[float, ...],
        price_values: tuple[float, ...],
        export_values: tuple[float, ...],
        carbon_values: tuple[float, ...],
        timestamps: tuple[object, ...],
        battery: Battery | None,
        grid_limit_kw: float,
        dt_hours: float,
        config: _Config,
        actions: tuple[_Action, ...],
        solve_time_s: float,
    ) -> Solution:
        soc = _initial_soc(battery, config) if battery is not None else 0.0
        charge: list[float] = []
        discharge: list[float] = []
        grid_import: list[float] = []
        grid_export: list[float] = []
        soc_values: list[float] = []
        curtailed: list[float] = []

        for demand_kw, pv_kw, action in zip(
            demand_values, pv_values, actions, strict=True
        ):
            step = _simulate_step(
                demand_kw=demand_kw,
                pv_kw=pv_kw,
                action=action,
                soc=soc,
                battery=battery,
                grid_limit_kw=grid_limit_kw,
                dt_hours=dt_hours,
                power_use_factor=config.power_use_factor,
            )
            soc = step.soc
            charge.append(step.charge_kw)
            discharge.append(step.discharge_kw)
            grid_import.append(step.import_kw)
            grid_export.append(step.export_kw)
            soc_values.append(step.soc)
            curtailed.append(step.curtailed_kw)

        total_import = sum(grid_import) * dt_hours
        total_export = sum(grid_export) * dt_hours
        total_pv = sum(pv_values) * dt_hours
        total_demand = sum(demand_values) * dt_hours
        total_curtailed = sum(curtailed) * dt_hours
        total_cost = sum(
            imp * price * dt_hours - exp * export_price * dt_hours
            for imp, exp, price, export_price in zip(
                grid_import, grid_export, price_values, export_values, strict=True
            )
        )
        onsite_pv_used = max(0.0, total_pv - total_export - total_curtailed)
        peak_import = max(grid_import, default=0.0)
        no_storage_peak = max(
            (
                max(0.0, demand - pv)
                for demand, pv in zip(demand_values, pv_values, strict=True)
            ),
            default=0.0,
        )
        co2 = sum(
            imp * carbon * dt_hours
            for imp, carbon in zip(grid_import, carbon_values, strict=True)
        )
        throughput = (
            sum(c + d for c, d in zip(charge, discharge, strict=True)) * dt_hours
        )
        capacity = battery.capacity_kwh if battery is not None else 0.0

        kpis = KPIs(
            total_cost_eur=total_cost,
            peak_import_kw=peak_import,
            grid_import_kwh=total_import,
            grid_export_kwh=total_export,
            pv_generation_kwh=total_pv,
            pv_curtailed_kwh=total_curtailed,
            self_consumption_pct=(
                (onsite_pv_used / total_pv * 100.0) if total_pv > 0 else 0.0
            ),
            self_sufficiency_pct=(
                min(100.0, onsite_pv_used / total_demand * 100.0)
                if total_demand > 0
                else 0.0
            ),
            bess_cycles=throughput / (2.0 * capacity) if capacity > 0 else 0.0,
            bess_utilisation_pct=min(100.0, throughput / capacity * 100.0)
            if capacity > 0
            else 0.0,
            co2_kg=co2,
            co2_reduction_kg=0.0,
            peak_reduction_pct=(
                ((no_storage_peak - peak_import) / no_storage_peak * 100.0)
                if no_storage_peak > 0
                else 0.0
            ),
        )
        sequences = xr.Dataset(
            data_vars={
                "demand_kw": ("time", list(demand_values)),
                "pv_kw": ("time", list(pv_values)),
                "battery_charge_kw": ("time", charge),
                "battery_discharge_kw": ("time", discharge),
                "soc_kwh": ("time", soc_values),
                "curtailment_kw": ("time", curtailed),
                "grid_import_kw": ("time", grid_import),
                "grid_export_kw": ("time", grid_export),
            },
            coords={"time": list(timestamps)},
        )
        return Solution(
            status=OptimisationStatus.FEASIBLE,
            sequences=sequences,
            scalars=kpis.model_dump(),
            metadata=AlgorithmMetadata(
                name=self.name,
                description="Deterministic tabular Q-learning BESS dispatch.",
                solver="tabular-q-learning",
                supports_multi_building=False,
                supports_rl_step=False,
                requires_extras=(),
                extra_info={
                    "solve_time_s": solve_time_s,
                    "episodes": config.episodes,
                    "seed": config.seed,
                    "peak_penalty": config.peak_penalty,
                    "throughput_penalty": config.throughput_penalty,
                },
            ),
        )

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(
            name=self.name,
            description="Deterministic tabular Q-learning BESS dispatch.",
            solver="tabular-q-learning",
            supports_multi_building=False,
            supports_rl_step=False,
            requires_extras=(),
        )
