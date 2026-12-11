"""TROEF-style MILP dispatch algorithm."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import xarray as xr

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.results import AlgorithmMetadata, KPIs, OptimisationStatus, Solution
from ezcross_engine.scenario import Scenario

if TYPE_CHECKING:
    from scipy.optimize import Bounds, LinearConstraint, OptimizeResult

    from ezcross_engine.data import ForecastBundle
    from ezcross_engine.district import District

try:
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import lil_matrix

    _SCIPY_AVAILABLE = True
except ImportError:
    _SCIPY_AVAILABLE = False


@dataclass(frozen=True, slots=True)
class _BatteryInputs:
    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    soc_min_kwh: float
    soc_max_kwh: float
    initial_soc_kwh: float
    terminal_soc_kwh: float
    charge_efficiency: float
    discharge_efficiency: float
    cycle_budget: float | None
    ramp_kw_per_hour: float | None

    @property
    def has_storage(self) -> bool:
        return self.capacity_kwh > 0.0 and (
            self.max_charge_kw > 0.0 or self.max_discharge_kw > 0.0
        )


class _VarMap:
    BC = 0
    BD = 1
    SOC = 2
    GI = 3
    GE = 4
    BS = 5
    PS = 6
    VARS_PER_STEP = 7

    def __init__(self, horizon: int) -> None:
        self.horizon = horizon
        self.n_variables = self.VARS_PER_STEP * horizon

    def idx(self, step: int, var: int) -> int:
        return step * self.VARS_PER_STEP + var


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


def _override_float(scenario: Scenario, *keys: str, default: float) -> float:
    for key in keys:
        if key in scenario.overrides:
            return float(scenario.overrides[key])
        if key in scenario.metadata:
            value = scenario.metadata[key]
            if isinstance(value, (int, float)):
                return float(value)
    return default


def _normalise_fraction(value: float) -> float:
    return value / 100.0 if value > 1.0 else value


def _battery_inputs(scenario: Scenario, dt_hours: float) -> _BatteryInputs:
    battery = scenario.district.buildings[0].battery
    if battery is None:
        return _BatteryInputs(
            capacity_kwh=0.0,
            max_charge_kw=0.0,
            max_discharge_kw=0.0,
            soc_min_kwh=0.0,
            soc_max_kwh=0.0,
            initial_soc_kwh=0.0,
            terminal_soc_kwh=0.0,
            charge_efficiency=1.0,
            discharge_efficiency=1.0,
            cycle_budget=None,
            ramp_kw_per_hour=None,
        )

    initial_soc_fraction = _normalise_fraction(
        _override_float(
            scenario,
            "soc_initial",
            "bat_soc_init",
            default=battery.soc_initial,
        )
    )
    terminal_soc_fraction = _normalise_fraction(
        _override_float(
            scenario,
            "soc_last",
            "bat_soc_last",
            default=battery.soc_initial,
        )
    )
    power_use_factor = _normalise_fraction(
        _override_float(
            scenario,
            "power_use_factor",
            "power_use",
            "bat_power_use",
            default=1.0,
        )
    )
    cycle_limit = _override_float(
        scenario,
        "bat_cycle",
        "cycle_limit",
        default=battery.max_cycles_per_day,
    )
    cycle_budget = (
        cycle_limit * (scenario.horizon_hours * dt_hours / 24.0) * power_use_factor
        if battery.capacity_kwh > 0.0 and cycle_limit > 0.0
        else None
    )

    return _BatteryInputs(
        capacity_kwh=battery.capacity_kwh,
        max_charge_kw=battery.max_charge_kw,
        max_discharge_kw=battery.max_discharge_kw,
        soc_min_kwh=battery.capacity_kwh * battery.soc_min,
        soc_max_kwh=battery.capacity_kwh * battery.soc_max,
        initial_soc_kwh=battery.capacity_kwh * initial_soc_fraction,
        terminal_soc_kwh=battery.capacity_kwh * terminal_soc_fraction,
        charge_efficiency=battery.charge_efficiency,
        discharge_efficiency=battery.discharge_efficiency,
        cycle_budget=cycle_budget,
        ramp_kw_per_hour=battery.ramp_kw_per_hour,
    )


def _build_objective(var_map: _VarMap) -> np.ndarray:
    objective = np.zeros(var_map.n_variables, dtype=float)
    for step in range(var_map.horizon):
        objective[var_map.idx(step, _VarMap.GE)] = 1.0
        objective[var_map.idx(step, _VarMap.GI)] = 1e-6
    return objective


def _build_bounds(
    var_map: _VarMap,
    battery: _BatteryInputs,
    grid_limit_kw: float,
) -> Bounds:
    lower = np.zeros(var_map.n_variables, dtype=float)
    upper = np.zeros(var_map.n_variables, dtype=float)

    for step in range(var_map.horizon):
        lower[var_map.idx(step, _VarMap.BC)] = 0.0
        upper[var_map.idx(step, _VarMap.BC)] = battery.max_charge_kw
        lower[var_map.idx(step, _VarMap.BD)] = 0.0
        upper[var_map.idx(step, _VarMap.BD)] = battery.max_discharge_kw
        lower[var_map.idx(step, _VarMap.SOC)] = battery.soc_min_kwh
        upper[var_map.idx(step, _VarMap.SOC)] = battery.soc_max_kwh
        lower[var_map.idx(step, _VarMap.GI)] = 0.0
        upper[var_map.idx(step, _VarMap.GI)] = grid_limit_kw
        lower[var_map.idx(step, _VarMap.GE)] = 0.0
        upper[var_map.idx(step, _VarMap.GE)] = grid_limit_kw
        lower[var_map.idx(step, _VarMap.BS)] = 0.0
        upper[var_map.idx(step, _VarMap.BS)] = 1.0
        lower[var_map.idx(step, _VarMap.PS)] = 0.0
        upper[var_map.idx(step, _VarMap.PS)] = 1.0

    if not battery.has_storage:
        for step in range(var_map.horizon):
            lower[var_map.idx(step, _VarMap.BC)] = 0.0
            upper[var_map.idx(step, _VarMap.BC)] = 0.0
            lower[var_map.idx(step, _VarMap.BD)] = 0.0
            upper[var_map.idx(step, _VarMap.BD)] = 0.0
            lower[var_map.idx(step, _VarMap.SOC)] = 0.0
            upper[var_map.idx(step, _VarMap.SOC)] = 0.0
            lower[var_map.idx(step, _VarMap.BS)] = 0.0
            upper[var_map.idx(step, _VarMap.BS)] = 0.0

    return Bounds(lower, upper)


def _build_constraints(
    var_map: _VarMap,
    battery: _BatteryInputs,
    demand: tuple[float, ...],
    pv: tuple[float, ...],
    dt_hours: float,
    grid_limit_kw: float,
) -> list[LinearConstraint]:
    """Build MILP constraints using sparse matrices to avoid GBs of dense allocation.

    For a yearly horizon (8760 steps × 7 vars = 61320 columns), a single dense matrix
    is ~4.3 GB.  Each constraint here has at most 4 non-zeros per row, so sparse storage
    reduces total allocation by ~4 orders of magnitude.
    """
    constraints: list[LinearConstraint] = []
    H = var_map.horizon
    N = var_map.n_variables

    # ── Energy balance: GI - GE - BC + BD = demand - pv  (equality) ──────────
    balance = lil_matrix((H, N), dtype=float)
    balance_rhs = np.empty(H, dtype=float)
    for step in range(H):
        balance[step, var_map.idx(step, _VarMap.GI)] = 1.0
        balance[step, var_map.idx(step, _VarMap.GE)] = -1.0
        balance[step, var_map.idx(step, _VarMap.BC)] = -1.0
        balance[step, var_map.idx(step, _VarMap.BD)] = 1.0
        balance_rhs[step] = demand[step] - pv[step]
    constraints.append(LinearConstraint(balance.tocsr(), balance_rhs, balance_rhs))

    # ── SOC dynamics: SOC[t] - SOC[t-1] - η_c·BC[t] + BD[t]/η_d = 0  ────────
    soc = lil_matrix((H, N), dtype=float)
    soc_rhs = np.zeros(H, dtype=float)
    for step in range(H):
        soc[step, var_map.idx(step, _VarMap.SOC)] = 1.0
        soc[step, var_map.idx(step, _VarMap.BC)] = -battery.charge_efficiency * dt_hours
        soc[step, var_map.idx(step, _VarMap.BD)] = dt_hours / battery.discharge_efficiency
        if step == 0:
            soc_rhs[step] = battery.initial_soc_kwh
        else:
            soc[step, var_map.idx(step - 1, _VarMap.SOC)] = -1.0
    constraints.append(LinearConstraint(soc.tocsr(), soc_rhs, soc_rhs))

    if battery.has_storage:
        # ── Terminal SOC (equality) ───────────────────────────────────────────
        terminal = lil_matrix((1, N), dtype=float)
        terminal[0, var_map.idx(H - 1, _VarMap.SOC)] = 1.0
        constraints.append(
            LinearConstraint(
                terminal.tocsr(),
                np.array([battery.terminal_soc_kwh], dtype=float),
                np.array([battery.terminal_soc_kwh], dtype=float),
            )
        )

        # ── Battery/grid status-linked inequalities ────────────────────────
        charge_m = lil_matrix((H, N), dtype=float)
        discharge_m = lil_matrix((H, N), dtype=float)
        grid_import_m = lil_matrix((H, N), dtype=float)
        grid_export_m = lil_matrix((H, N), dtype=float)
        discharge_load_m = lil_matrix((H, N), dtype=float)

        for step in range(H):
            # BC ≤ (1-BS) · max_charge  →  BC + BS·max_charge ≤ max_charge
            # BS=0 (charging mode): BC ≤ max_charge; BS=1 (discharging): BC ≤ 0
            charge_m[step, var_map.idx(step, _VarMap.BC)] = 1.0
            charge_m[step, var_map.idx(step, _VarMap.BS)] = battery.max_charge_kw

            # BD ≤ BS · max_discharge  →  BD - BS·max_discharge ≤ 0
            # BS=1 (discharging mode): BD ≤ max_discharge; BS=0: BD ≤ 0
            discharge_m[step, var_map.idx(step, _VarMap.BD)] = 1.0
            discharge_m[step, var_map.idx(step, _VarMap.BS)] = -battery.max_discharge_kw

            grid_import_m[step, var_map.idx(step, _VarMap.GI)] = 1.0
            grid_import_m[step, var_map.idx(step, _VarMap.PS)] = -grid_limit_kw

            grid_export_m[step, var_map.idx(step, _VarMap.GE)] = 1.0
            grid_export_m[step, var_map.idx(step, _VarMap.PS)] = grid_limit_kw

            positive_load = max(demand[step] - pv[step], 0.0)
            discharge_load_m[step, var_map.idx(step, _VarMap.BD)] = 1.0
            discharge_load_m[step, var_map.idx(step, _VarMap.BS)] = -positive_load

        constraints.append(
            LinearConstraint(
                charge_m.tocsr(),
                -np.full(H, np.inf),
                np.full(H, battery.max_charge_kw),
            )
        )
        constraints.append(
            LinearConstraint(
                discharge_m.tocsr(),
                -np.full(H, np.inf),
                np.zeros(H, dtype=float),
            )
        )
        # BD ≤ BS · max(0, demand-pv)
        constraints.append(
            LinearConstraint(
                discharge_load_m.tocsr(),
                -np.full(H, np.inf),
                np.zeros(H, dtype=float),
            )
        )
        # GI ≤ PS · grid_limit
        constraints.append(
            LinearConstraint(
                grid_import_m.tocsr(),
                -np.full(H, np.inf),
                np.zeros(H, dtype=float),
            )
        )
        # GE ≤ (1-PS) · grid_limit  →  GE + PS·grid_limit ≤ grid_limit
        constraints.append(
            LinearConstraint(
                grid_export_m.tocsr(),
                -np.full(H, np.inf),
                np.full(H, grid_limit_kw),
            )
        )

        if battery.cycle_budget is not None:
            cycle_m = lil_matrix((1, N), dtype=float)
            coeff = dt_hours / (2.0 * battery.capacity_kwh)
            for step in range(H):
                cycle_m[0, var_map.idx(step, _VarMap.BC)] = coeff
                cycle_m[0, var_map.idx(step, _VarMap.BD)] = coeff
            constraints.append(
                LinearConstraint(
                    cycle_m.tocsr(),
                    -np.array([np.inf], dtype=float),
                    np.array([battery.cycle_budget], dtype=float),
                )
            )

        if battery.ramp_kw_per_hour is not None and H > 1:
            rows = 2 * (H - 1)
            ramp_m = lil_matrix((rows, N), dtype=float)
            row = 0
            for step in range(1, H):
                ramp_m[row, var_map.idx(step, _VarMap.BC)] = 1.0
                ramp_m[row, var_map.idx(step - 1, _VarMap.BC)] = -1.0
                row += 1
                ramp_m[row, var_map.idx(step, _VarMap.BD)] = 1.0
                ramp_m[row, var_map.idx(step - 1, _VarMap.BD)] = -1.0
                row += 1
            limit = np.full(rows, battery.ramp_kw_per_hour * dt_hours, dtype=float)
            constraints.append(LinearConstraint(ramp_m.tocsr(), -limit, limit))

    else:
        # No battery — only grid-status linking
        grid_import_m = lil_matrix((H, N), dtype=float)
        grid_export_m = lil_matrix((H, N), dtype=float)
        for step in range(H):
            grid_import_m[step, var_map.idx(step, _VarMap.GI)] = 1.0
            grid_import_m[step, var_map.idx(step, _VarMap.PS)] = -grid_limit_kw
            grid_export_m[step, var_map.idx(step, _VarMap.GE)] = 1.0
            grid_export_m[step, var_map.idx(step, _VarMap.PS)] = grid_limit_kw
        constraints.append(
            LinearConstraint(
                grid_import_m.tocsr(),
                -np.full(H, np.inf),
                np.zeros(H, dtype=float),
            )
        )
        constraints.append(
            LinearConstraint(
                grid_export_m.tocsr(),
                -np.full(H, np.inf),
                np.full(H, grid_limit_kw),
            )
        )

    return constraints


def _build_scalars(
    solution_vectors: dict[str, np.ndarray],
    battery: _BatteryInputs,
    price: tuple[float, ...] | None,
    export_price: tuple[float, ...] | None,
    dt_hours: float,
) -> dict[str, float]:
    grid_import = solution_vectors["grid_import_kw"]
    grid_export = solution_vectors["grid_export_kw"]
    battery_charge = solution_vectors["battery_charge_kw"]
    battery_discharge = solution_vectors["battery_discharge_kw"]
    demand = solution_vectors["demand_kw"]
    pv = solution_vectors["pv_kw"]

    price_values = np.asarray(
        price if price is not None else tuple([0.1] * len(grid_import))
    )
    export_values = np.asarray(
        export_price if export_price is not None else tuple([0.05] * len(grid_import))
    )
    total_import = float(grid_import.sum() * dt_hours)
    total_export = float(grid_export.sum() * dt_hours)
    total_pv = float(pv.sum() * dt_hours)
    total_demand = float(demand.sum() * dt_hours)
    total_cost = float(
        ((grid_import * price_values) - (grid_export * export_values)).sum()
        * dt_hours
    )
    throughput = float((battery_charge.sum() + battery_discharge.sum()) * dt_hours)
    onsite_pv_used = max(0.0, total_pv - total_export)
    no_storage_peak = max(
        (max(0.0, d - p) for d, p in zip(demand, pv, strict=True)),
        default=0.0,
    )
    peak_import = float(grid_import.max(initial=0.0))
    peak_reduction = (
        (no_storage_peak - peak_import) / no_storage_peak * 100.0
        if no_storage_peak > 0
        else 0.0
    )
    bess_cycles = (
        throughput / (2.0 * battery.capacity_kwh)
        if battery.capacity_kwh > 0
        else 0.0
    )
    bess_utilisation = (
        min(100.0, throughput / battery.capacity_kwh * 100.0)
        if battery.capacity_kwh > 0
        else 0.0
    )

    return KPIs(
        total_cost_eur=total_cost,
        peak_import_kw=peak_import,
        grid_import_kwh=total_import,
        grid_export_kwh=total_export,
        pv_generation_kwh=total_pv,
        pv_curtailed_kwh=0.0,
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
        co2_kg=0.0,
        co2_reduction_kg=0.0,
        peak_reduction_pct=peak_reduction,
    ).model_dump()


class MILPDispatch(OptimizationAlgorithm):
    """TROEF-like building MILP with yearly CSV-compatible outputs."""

    def __init__(
        self,
        solver: str = "scipy-milp",
        time_limit_s: float = 60.0,
        mip_gap: float = 0.01,
    ) -> None:
        if not _SCIPY_AVAILABLE:
            raise ImportError(
                "MILPDispatch requires scipy. Install it with: "
                "pip install ezcross-engine[milp]"
            )
        self._solver = solver
        self._time_limit_s = time_limit_s
        self._mip_gap = mip_gap

    @property
    def name(self) -> str:
        return "milp"

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        scenario = _coerce_scenario(district, forecast)
        sliced = scenario.slice_forecasts()
        dt_hours = sliced.demand.cadence_minutes / 60.0
        battery = _battery_inputs(scenario, dt_hours)
        demand = tuple(float(value) for value in sliced.demand.values)
        pv = tuple(float(value) for value in sliced.pv.values)
        var_map = _VarMap(scenario.horizon_hours)
        bounds = _build_bounds(var_map, battery, scenario.district.grid_limit_kw)
        constraints = _build_constraints(
            var_map,
            battery,
            demand,
            pv,
            dt_hours,
            scenario.district.grid_limit_kw,
        )
        integrality = np.zeros(var_map.n_variables, dtype=int)
        for step in range(var_map.horizon):
            integrality[var_map.idx(step, _VarMap.BS)] = 1
            integrality[var_map.idx(step, _VarMap.PS)] = 1

        t0 = time.perf_counter()
        result: OptimizeResult = milp(
            c=_build_objective(var_map),
            integrality=integrality,
            bounds=bounds,
            constraints=constraints,
            options={
                "time_limit": self._time_limit_s,
                "mip_rel_gap": self._mip_gap,
            },
        )
        solve_time = round(time.perf_counter() - t0, 4)

        if result.x is None:
            raise RuntimeError(
                f"MILP solve failed with status {result.status}: {result.message}"
            )

        values = np.asarray(result.x, dtype=float)
        battery_charge = np.array(
            [
                max(0.0, values[var_map.idx(step, _VarMap.BC)])
                for step in range(var_map.horizon)
            ],
            dtype=float,
        )
        battery_discharge = np.array(
            [
                max(0.0, values[var_map.idx(step, _VarMap.BD)])
                for step in range(var_map.horizon)
            ],
            dtype=float,
        )
        soc_kwh = np.array(
            [
                max(0.0, values[var_map.idx(step, _VarMap.SOC)])
                for step in range(var_map.horizon)
            ],
            dtype=float,
        )
        grid_import = np.array(
            [
                max(0.0, values[var_map.idx(step, _VarMap.GI)])
                for step in range(var_map.horizon)
            ],
            dtype=float,
        )
        grid_export = np.array(
            [
                max(0.0, values[var_map.idx(step, _VarMap.GE)])
                for step in range(var_map.horizon)
            ],
            dtype=float,
        )
        battery_mode = np.array(
            [
                float(round(values[var_map.idx(step, _VarMap.BS)]))
                for step in range(var_map.horizon)
            ],
            dtype=float,
        )
        power_exchange_mode = np.array(
            [
                float(round(values[var_map.idx(step, _VarMap.PS)]))
                for step in range(var_map.horizon)
            ],
            dtype=float,
        )
        soc_fraction = (
            soc_kwh / battery.capacity_kwh
            if battery.capacity_kwh > 0
            else np.full(var_map.horizon, 0.5)
        )

        solution_vectors = {
            "demand_kw": np.asarray(demand, dtype=float),
            "pv_kw": np.asarray(pv, dtype=float),
            "battery_charge_kw": battery_charge,
            "battery_discharge_kw": battery_discharge,
            "soc_kwh": soc_kwh,
            "soc_fraction": soc_fraction,
            "grid_import_kw": grid_import,
            "grid_export_kw": grid_export,
            "battery_status": battery_mode,
            "power_exchange_status": power_exchange_mode,
            "thermal_demand_kw": np.zeros(var_map.horizon, dtype=float),
        }

        status = (
            OptimisationStatus.OPTIMAL
            if result.status == 0
            else OptimisationStatus.FEASIBLE
        )
        price = sliced.price.values if sliced.price is not None else None
        export_price = (
            sliced.pricing_export.values
            if sliced.pricing_export is not None
            else None
        )

        sequences = xr.Dataset(
            data_vars={
                name: ("time", data.tolist()) for name, data in solution_vectors.items()
            },
            coords={"time": list(sliced.demand.timestamps)},
        )
        return Solution(
            status=status,
            sequences=sequences,
            scalars=_build_scalars(
                solution_vectors,
                battery,
                price,
                export_price,
                dt_hours,
            ),
            metadata=AlgorithmMetadata(
                name=self.name,
                description="TROEF-style MILP that minimises yearly grid export.",
                solver=self._solver,
                supports_multi_building=False,
                supports_rl_step=False,
                requires_extras=("milp",),
                extra_info={
                    "solve_time_s": solve_time,
                    "mip_gap": self._mip_gap,
                    "scipy_status": int(result.status),
                    "scipy_message": str(result.message),
                    "battery_capacity_kwh": battery.capacity_kwh,
                    "initial_soc_kwh": battery.initial_soc_kwh,
                    "terminal_soc_kwh": battery.terminal_soc_kwh,
                    "cycle_budget": battery.cycle_budget,
                },
            ),
        )

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(
            name=self.name,
            description="TROEF-style MILP that minimises yearly grid export.",
            solver=self._solver,
            supports_multi_building=False,
            supports_rl_step=False,
            requires_extras=("milp",),
            extra_info={"time_limit_s": self._time_limit_s, "mip_gap": self._mip_gap},
        )
