"""Local simulation engine wrapping existing building & demand calculations.

Wraps pure calculation modules under ``app.services.calculations``:
- ``troef_building_solver.py`` + ``troef_building_kpis.py``
- ``demand_electricity.py``, ``demand_heating.py``, ``demand_cooling.py``,
  ``demand_dhw.py``, ``demand_emobility.py``, ``outdoor_temperature.py``

Emits deterministic multi-stage progress events
(``validating`` -> ``building_profiles`` -> ``solving_dispatch`` ->
``computing_kpis`` -> ``completed``) and honours cooperative cancellation
between every stage.
"""

from __future__ import annotations

import math
from dataclasses import asdict
from typing import Any

import numpy as np

from app.services.calculations.demand_cooling import (
    T_COOLING_THRESHOLD,
    generate_cooling_profile,
)
from app.services.calculations.demand_dhw import generate_dhw_profile
from app.services.calculations.demand_electricity import generate_electricity_profile
from app.services.calculations.demand_emobility import generate_emobility_profile
from app.services.calculations.demand_heating import (
    T_SET_DEFAULT,
    generate_heating_profile,
)
from app.services.calculations.outdoor_temperature import generate_temperature_profile
from app.services.calculations.troef_building_kpis import TroefKpiResult, compute_kpis
from app.services.calculations.troef_building_solver import (
    TroefSolverInput,
    solve_building_day,
    solve_building_year,
)
from app.services.local_engines.contract import (
    CancellationToken,
    EngineDescriptor,
    EngineRunRequest,
    EngineRunResult,
    EngineValidationError,
    ProgressCallback,
    emit_progress,
)

SIMULATION_ALGORITHMS: tuple[str, ...] = (
    "troef_building_year",
    "troef_building_day",
    "demand_profiles",
)


def _require_float_list(
    inputs: dict[str, Any],
    key: str,
    *,
    allow_missing: bool = False,
) -> list[float] | None:
    if key not in inputs or inputs[key] is None:
        if allow_missing:
            return None
        raise EngineValidationError(f"Missing required input '{key}'")
    raw = inputs[key]
    if not isinstance(raw, list) or len(raw) == 0:
        raise EngineValidationError(
            f"Input '{key}' must be a non-empty list of numbers"
        )
    out: list[float] = []
    for idx, val in enumerate(raw):
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise EngineValidationError(
                f"Input '{key}[{idx}]' must be numeric, got {type(val).__name__}"
            )
        fval = float(val)
        if not math.isfinite(fval):
            raise EngineValidationError(f"Input '{key}[{idx}]' must be finite")
        out.append(fval)
    return out


def _require_float(
    inputs: dict[str, Any],
    key: str,
    *,
    default: float | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    raw = inputs.get(key, default)
    if raw is None:
        raise EngineValidationError(f"Missing required numeric input '{key}'")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise EngineValidationError(
            f"Input '{key}' must be numeric, got {type(raw).__name__}"
        )
    value = float(raw)
    if not math.isfinite(value):
        raise EngineValidationError(f"Input '{key}' must be finite")
    if strictly_positive and value <= 0.0:
        raise EngineValidationError(f"Input '{key}' must be > 0")
    if min_value is not None and value < min_value:
        raise EngineValidationError(f"Input '{key}' must be >= {min_value}")
    if max_value is not None and value > max_value:
        raise EngineValidationError(f"Input '{key}' must be <= {max_value}")
    return value


def _require_int(
    inputs: dict[str, Any],
    key: str,
    *,
    default: int | None = None,
    min_value: int | None = None,
) -> int:
    raw = inputs.get(key, default)
    if raw is None:
        raise EngineValidationError(f"Missing required integer input '{key}'")
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise EngineValidationError(
            f"Input '{key}' must be an integer, got {type(raw).__name__}"
        )
    if min_value is not None and raw < min_value:
        raise EngineValidationError(f"Input '{key}' must be >= {min_value}")
    return raw


class LocalSimulationEngine:
    """Local simulation engine implementing ``LocalEngineProtocol``."""

    ENGINE_ID = "local-simulation"

    def __init__(self) -> None:
        self._descriptor = EngineDescriptor(
            engine_id=self.ENGINE_ID,
            name="Local Building & Demand Simulation Engine",
            version="1.0.0",
            capability="simulation",
            algorithms=list(SIMULATION_ALGORITHMS),
            supports_cancel=True,
            supports_progress=True,
            publishable_to_ioe=True,
            description=(
                "Runs TROEF building dispatch simulation and multi-carrier "
                "building demand profile calculations locally."
            ),
        )

    def describe(self) -> EngineDescriptor:
        return self._descriptor

    def validate_inputs(self, request: EngineRunRequest) -> None:
        if request.capability != "simulation":
            raise EngineValidationError(
                f"LocalSimulationEngine only supports capability 'simulation', "
                f"got '{request.capability}'"
            )
        if request.algorithm not in SIMULATION_ALGORITHMS:
            raise EngineValidationError(
                f"Unsupported simulation algorithm '{request.algorithm}'. "
                f"Supported: {', '.join(SIMULATION_ALGORITHMS)}"
            )

        inputs = request.inputs
        if request.algorithm in ("troef_building_year", "troef_building_day"):
            self._validate_troef_inputs(
                inputs, is_day=request.algorithm == "troef_building_day"
            )
        else:
            self._validate_demand_profile_inputs(inputs)

    def _validate_troef_inputs(
        self,
        inputs: dict[str, Any],
        *,
        is_day: bool,
    ) -> None:
        demand = _require_float_list(inputs, "demand")
        pv = _require_float_list(inputs, "pv")
        assert demand is not None and pv is not None
        if len(demand) != len(pv):
            raise EngineValidationError(
                f"Inputs 'demand' (len={len(demand)}) and 'pv' (len={len(pv)}) "
                "must have equal length"
            )

        prices_import = _require_float_list(inputs, "prices_import", allow_missing=True)
        prices_export = _require_float_list(inputs, "prices_export", allow_missing=True)
        if prices_import is not None and len(prices_import) != len(demand):
            raise EngineValidationError(
                "Input 'prices_import' must match length of 'demand'"
            )
        if prices_export is not None and len(prices_export) != len(demand):
            raise EngineValidationError(
                "Input 'prices_export' must match length of 'demand'"
            )

        _require_float(inputs, "bat_cap", default=0.0, min_value=0.0)
        _require_float(inputs, "bat_lim_rate", default=0.0, min_value=0.0)
        _require_float(
            inputs, "bat_ch_eff", default=0.95, strictly_positive=True, max_value=1.0
        )
        _require_float(
            inputs, "bat_disch_eff", default=0.95, strictly_positive=True, max_value=1.0
        )
        soc_min = _require_float(
            inputs, "soc_min", default=0.1, min_value=0.0, max_value=1.0
        )
        soc_max = _require_float(
            inputs, "soc_max", default=0.9, min_value=0.0, max_value=1.0
        )
        if soc_min > soc_max:
            raise EngineValidationError("Input 'soc_min' must be <= 'soc_max'")
        soc_last = _require_float(
            inputs, "soc_last", default=0.5, min_value=0.0, max_value=1.0
        )
        if not (soc_min <= soc_last <= soc_max):
            raise EngineValidationError(
                "Input 'soc_last' must lie within [soc_min, soc_max]"
            )
        _require_int(inputs, "bat_cycle", default=0, min_value=0)
        _require_float(inputs, "sim_power_contract", default=100.0, min_value=0.0)

        if is_day:
            day_index = _require_int(inputs, "day_index", default=0, min_value=0)
            if (day_index + 1) * 24 > len(demand):
                raise EngineValidationError(
                    f"Input 'day_index={day_index}' exceeds demand horizon of "
                    f"{len(demand)} hours"
                )

    def _validate_demand_profile_inputs(self, inputs: dict[str, Any]) -> None:
        building_type = inputs.get("building_type")
        if not isinstance(building_type, str) or not building_type.strip():
            raise EngineValidationError(
                "Input 'building_type' must be a non-empty string"
            )
        _require_float(inputs, "floor_area_m2", strictly_positive=True)
        country = inputs.get("country", "NL")
        if not isinstance(country, str) or not country.strip():
            raise EngineValidationError("Input 'country' must be a non-empty string")
        _require_float_list(inputs, "temps", allow_missing=True)
        _require_float(inputs, "t_set", default=T_SET_DEFAULT)
        _require_float(inputs, "t_threshold", default=T_COOLING_THRESHOLD)
        _require_int(inputs, "num_chargers", default=0, min_value=0)
        _require_float(inputs, "charger_kw", default=11.0, min_value=0.0)
        _require_float(inputs, "utilization", default=0.3, min_value=0.0, max_value=1.0)

    async def run(
        self,
        request: EngineRunRequest,
        progress_cb: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> EngineRunResult:
        job_id = request.job_id or "adhoc-simulation"

        # Stage 1: validating
        cancel_token.raise_if_cancelled()
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            stage="validating",
            percent=10.0,
            status="running",
            message=f"Validating inputs for {request.algorithm}",
        )
        self.validate_inputs(request)
        cancel_token.raise_if_cancelled()

        if request.algorithm in ("troef_building_year", "troef_building_day"):
            return await self._run_troef_building(
                job_id=job_id,
                request=request,
                progress_cb=progress_cb,
                cancel_token=cancel_token,
            )
        return await self._run_demand_profiles(
            job_id=job_id,
            request=request,
            progress_cb=progress_cb,
            cancel_token=cancel_token,
        )

    async def _run_troef_building(
        self,
        *,
        job_id: str,
        request: EngineRunRequest,
        progress_cb: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> EngineRunResult:
        inputs = request.inputs

        # Stage 2: building_profiles
        cancel_token.raise_if_cancelled()
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            stage="building_profiles",
            percent=35.0,
            status="running",
            message="Preparing hourly demand, PV, and tariff profiles",
        )
        demand = [float(v) for v in inputs["demand"]]
        pv = [float(v) for v in inputs["pv"]]
        n = len(demand)
        prices_import = (
            [float(v) for v in inputs["prices_import"]]
            if inputs.get("prices_import") is not None
            else [0.22] * n
        )
        prices_export = (
            [float(v) for v in inputs["prices_export"]]
            if inputs.get("prices_export") is not None
            else [0.08] * n
        )
        solver_input = TroefSolverInput(
            demand=demand,
            pv=pv,
            prices_import=prices_import,
            prices_export=prices_export,
            bat_cap=float(inputs.get("bat_cap", 0.0)),
            bat_lim_rate=float(inputs.get("bat_lim_rate", 0.0)),
            bat_ch_eff=float(inputs.get("bat_ch_eff", 0.95)),
            bat_disch_eff=float(inputs.get("bat_disch_eff", 0.95)),
            soc_max=float(inputs.get("soc_max", 0.9)),
            soc_min=float(inputs.get("soc_min", 0.1)),
            soc_last=float(inputs.get("soc_last", 0.5)),
            bat_cycle=int(inputs.get("bat_cycle", 0)),
            sim_power_contract=float(inputs.get("sim_power_contract", 100.0)),
        )
        cancel_token.raise_if_cancelled()

        # Stage 3: solving_dispatch
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            stage="solving_dispatch",
            percent=70.0,
            status="running",
            message=f"Solving TROEF building dispatch ({request.algorithm})",
        )
        if request.algorithm == "troef_building_day":
            day_index = int(inputs.get("day_index", 0))
            dispatch = solve_building_day(solver_input, day_index)
            start = day_index * 24
            end = start + 24
            eval_demand = solver_input.demand[start:end]
            eval_pv = solver_input.pv[start:end]
            eval_prices_import = solver_input.prices_import[start:end]
            eval_prices_export = solver_input.prices_export[start:end]
        else:
            dispatch = solve_building_year(solver_input)
            eval_demand = solver_input.demand
            eval_pv = solver_input.pv
            eval_prices_import = solver_input.prices_import
            eval_prices_export = solver_input.prices_export
        cancel_token.raise_if_cancelled()

        # Stage 4: computing_kpis
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            stage="computing_kpis",
            percent=90.0,
            status="running",
            message="Computing building self-consumption, self-sufficiency, and cost KPIs",
        )
        kpi_obj = compute_kpis(
            pv=eval_pv,
            p_export=dispatch.p_export,
            demand=np.asarray(eval_demand, dtype=float),
            p_import=dispatch.p_import,
            bat_cap=solver_input.bat_cap,
            b_charge=dispatch.b_charge,
            prices_import=eval_prices_import,
            prices_export=eval_prices_export,
        )
        assert isinstance(kpi_obj, TroefKpiResult)
        kpis = asdict(kpi_obj)
        series = {
            "p_import": dispatch.p_import,
            "p_export": dispatch.p_export,
            "b_charge": dispatch.b_charge,
            "b_discharge": dispatch.b_discharge,
            "soc": dispatch.soc,
        }
        cancel_token.raise_if_cancelled()

        # Stage 5: completed
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            stage="completed",
            percent=100.0,
            status="completed",
            message=f"Completed {request.algorithm}",
            metrics_preview=kpis,
        )
        return EngineRunResult(
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            algorithm=request.algorithm,
            status="completed",
            kpis=kpis,
            series=series,
            outputs={"dispatch": series, "kpis": kpis},
        )

    async def _run_demand_profiles(
        self,
        *,
        job_id: str,
        request: EngineRunRequest,
        progress_cb: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> EngineRunResult:
        inputs = request.inputs
        building_type = str(inputs["building_type"])
        floor_area_m2 = float(inputs["floor_area_m2"])
        country = str(inputs.get("country", "NL"))
        t_set = float(inputs.get("t_set", T_SET_DEFAULT))
        t_threshold = float(inputs.get("t_threshold", T_COOLING_THRESHOLD))
        num_chargers = int(inputs.get("num_chargers", 0))
        charger_kw = float(inputs.get("charger_kw", 11.0))
        utilization = float(inputs.get("utilization", 0.3))

        # Stage 2: building_profiles
        cancel_token.raise_if_cancelled()
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            stage="building_profiles",
            percent=35.0,
            status="running",
            message="Generating outdoor temperature and electricity/DHW profiles",
        )
        temps = (
            [float(v) for v in inputs["temps"]]
            if inputs.get("temps") is not None
            else generate_temperature_profile(country)
        )
        electricity = generate_electricity_profile(building_type, floor_area_m2)
        dhw = generate_dhw_profile(building_type, floor_area_m2)
        cancel_token.raise_if_cancelled()

        # Stage 3: solving_dispatch
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            stage="solving_dispatch",
            percent=70.0,
            status="running",
            message="Generating heating, cooling, and e-mobility demand profiles",
        )
        heating = generate_heating_profile(
            temps, building_type, floor_area_m2, t_set=t_set, country=country
        )
        cooling = generate_cooling_profile(
            temps, building_type, floor_area_m2, t_threshold=t_threshold
        )
        emobility = (
            generate_emobility_profile(num_chargers, charger_kw, utilization)
            if num_chargers > 0
            else [0.0] * len(electricity)
        )
        cancel_token.raise_if_cancelled()

        # Stage 4: computing_kpis
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            stage="computing_kpis",
            percent=90.0,
            status="running",
            message="Aggregating multi-carrier demand totals and peaks",
        )
        horizon = min(
            len(electricity), len(heating), len(cooling), len(dhw), len(emobility)
        )
        total_demand = [
            round(
                electricity[h] + heating[h] + cooling[h] + dhw[h] + emobility[h],
                4,
            )
            for h in range(horizon)
        ]
        kpis: dict[str, Any] = {
            "annual_electricity_kwh": round(sum(electricity), 2),
            "annual_heating_kwh": round(sum(heating), 2),
            "annual_cooling_kwh": round(sum(cooling), 2),
            "annual_dhw_kwh": round(sum(dhw), 2),
            "annual_emobility_kwh": round(sum(emobility), 2),
            "annual_total_kwh": round(sum(total_demand), 2),
            "peak_demand_kw": round(max(total_demand), 4) if total_demand else 0.0,
        }
        series: dict[str, Any] = {
            "electricity_kwh": electricity,
            "heating_kwh": heating,
            "cooling_kwh": cooling,
            "dhw_kwh": dhw,
            "emobility_kwh": emobility,
            "total_demand_kwh": total_demand,
            "temps_c": temps,
        }
        cancel_token.raise_if_cancelled()

        # Stage 5: completed
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            stage="completed",
            percent=100.0,
            status="completed",
            message="Completed demand_profiles simulation",
            metrics_preview=kpis,
        )
        return EngineRunResult(
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="simulation",
            algorithm=request.algorithm,
            status="completed",
            kpis=kpis,
            series=series,
            outputs={"profiles": series, "kpis": kpis},
        )
