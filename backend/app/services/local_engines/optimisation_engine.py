"""Local optimisation engine wrapping LEC dispatch and asset sizing calculations.

Wraps pure calculation modules under ``app.services.calculations``:
- ``troef_lec_profile.py`` + ``troef_lec_solver.py`` + ``troef_lec_kpis.py``
- ``sizing.py`` + ``costs.py``

Emits deterministic multi-stage progress events
(``validating`` -> ``preparing_lec`` -> ``optimising_dispatch`` ->
``computing_kpis`` -> ``completed``) and honours cooperative cancellation
between every stage.
"""

from __future__ import annotations

import math
from dataclasses import asdict
from typing import Any

from app.services.calculations.costs import (
    calc_annual_opex,
    calc_capex,
    calc_lcoe,
    calc_npv,
    calc_simple_payback,
)
from app.services.calculations.sizing import (
    recommend_battery,
    recommend_ev_chargers,
    recommend_heat_pump,
    recommend_solar_pv,
)
from app.services.calculations.troef_lec_kpis import compute_lec_kpis
from app.services.calculations.troef_lec_profile import (
    LECBuildingProfileInput,
    build_lec_profile,
)
from app.services.calculations.troef_lec_solver import (
    LECTopologyRow,
    solve_lec_dispatch,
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

OPTIMISATION_ALGORITHMS: tuple[str, ...] = (
    "troef_lec_dispatch",
    "asset_sizing",
)

_TOPOLOGY_REQUIRED_FIELDS: tuple[str, ...] = (
    "bus",
    "name",
    "ps_limit_kw",
    "ph_limit_kw",
    "soc_ini_pct",
    "soc_max_pct",
    "soc_min_pct",
    "pess_limit_kw",
    "battery_capacity_kwh",
    "e_cycle",
    "pess_ramp_kw",
    "eff_ch_pct",
    "eff_dis_pct",
)


def _check_finite_number(
    value: Any,
    label: str,
    *,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EngineValidationError(
            f"Input '{label}' must be numeric, got {type(value).__name__}"
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise EngineValidationError(f"Input '{label}' must be finite")
    if strictly_positive and fval <= 0.0:
        raise EngineValidationError(f"Input '{label}' must be > 0")
    if min_value is not None and fval < min_value:
        raise EngineValidationError(f"Input '{label}' must be >= {min_value}")
    return fval


def _check_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise EngineValidationError(
            f"Input '{label}' must be an int, got {type(value).__name__}"
        )
    return value


def _optional_float(inputs: dict[str, Any], key: str, default: float) -> float:
    raw = inputs.get(key)
    return float(raw) if raw is not None else default


def _parse_building_input(raw: Any, idx: int) -> LECBuildingProfileInput:
    if isinstance(raw, LECBuildingProfileInput):
        return raw
    if not isinstance(raw, dict):
        raise EngineValidationError(
            f"Input 'buildings[{idx}]' must be a dict or LECBuildingProfileInput"
        )
    for required in ("building_id", "building_name", "demand_kw", "pv_kw"):
        if required not in raw:
            raise EngineValidationError(
                f"Input 'buildings[{idx}]' missing required field '{required}'"
            )
    demand_kw = raw["demand_kw"]
    pv_kw = raw["pv_kw"]
    if not isinstance(demand_kw, list) or not isinstance(pv_kw, list):
        raise EngineValidationError(
            f"Input 'buildings[{idx}]' fields 'demand_kw' and 'pv_kw' must be lists"
        )
    return LECBuildingProfileInput(
        building_id=_check_int(raw["building_id"], f"buildings[{idx}].building_id"),
        building_name=str(raw["building_name"]),
        demand_kw=[
            _check_finite_number(v, f"buildings[{idx}].demand_kw[{i}]")
            for i, v in enumerate(demand_kw)
        ],
        pv_kw=[
            _check_finite_number(v, f"buildings[{idx}].pv_kw[{i}]")
            for i, v in enumerate(pv_kw)
        ],
    )


def _parse_topology_row(raw: Any, idx: int) -> LECTopologyRow:
    if isinstance(raw, LECTopologyRow):
        return raw
    if not isinstance(raw, dict):
        raise EngineValidationError(
            f"Input 'topology[{idx}]' must be a dict or LECTopologyRow"
        )
    for field_name in _TOPOLOGY_REQUIRED_FIELDS:
        if field_name not in raw:
            raise EngineValidationError(
                f"Input 'topology[{idx}]' missing required field '{field_name}'"
            )
    return LECTopologyRow(
        bus=_check_int(raw["bus"], f"topology[{idx}].bus"),
        name=str(raw["name"]),
        ps_limit_kw=_check_finite_number(
            raw["ps_limit_kw"], f"topology[{idx}].ps_limit_kw", min_value=0.0
        ),
        ph_limit_kw=_check_finite_number(
            raw["ph_limit_kw"], f"topology[{idx}].ph_limit_kw", min_value=0.0
        ),
        soc_ini_pct=_check_finite_number(
            raw["soc_ini_pct"], f"topology[{idx}].soc_ini_pct", min_value=0.0
        ),
        soc_max_pct=_check_finite_number(
            raw["soc_max_pct"], f"topology[{idx}].soc_max_pct", min_value=0.0
        ),
        soc_min_pct=_check_finite_number(
            raw["soc_min_pct"], f"topology[{idx}].soc_min_pct", min_value=0.0
        ),
        pess_limit_kw=_check_finite_number(
            raw["pess_limit_kw"], f"topology[{idx}].pess_limit_kw", min_value=0.0
        ),
        battery_capacity_kwh=_check_finite_number(
            raw["battery_capacity_kwh"],
            f"topology[{idx}].battery_capacity_kwh",
            min_value=0.0,
        ),
        e_cycle=_check_finite_number(
            raw["e_cycle"], f"topology[{idx}].e_cycle", min_value=0.0
        ),
        pess_ramp_kw=_check_finite_number(
            raw["pess_ramp_kw"], f"topology[{idx}].pess_ramp_kw", min_value=0.0
        ),
        eff_ch_pct=_check_finite_number(
            raw["eff_ch_pct"], f"topology[{idx}].eff_ch_pct", strictly_positive=True
        ),
        eff_dis_pct=_check_finite_number(
            raw["eff_dis_pct"], f"topology[{idx}].eff_dis_pct", strictly_positive=True
        ),
    )


class LocalOptimisationEngine:
    """Local optimisation engine implementing ``LocalEngineProtocol``."""

    ENGINE_ID = "local-optimisation"

    def __init__(self) -> None:
        self._descriptor = EngineDescriptor(
            engine_id=self.ENGINE_ID,
            name="Local LEC Dispatch & Asset Sizing Optimisation Engine",
            version="1.0.0",
            capability="optimisation",
            algorithms=list(OPTIMISATION_ALGORITHMS),
            supports_cancel=True,
            supports_progress=True,
            publishable_to_ioe=True,
            description=(
                "Runs TROEF Local Energy Community dispatch optimisation and "
                "asset sizing / economic evaluation calculations locally."
            ),
        )

    def describe(self) -> EngineDescriptor:
        return self._descriptor

    def validate_inputs(self, request: EngineRunRequest) -> None:
        if request.capability != "optimisation":
            raise EngineValidationError(
                f"LocalOptimisationEngine only supports capability 'optimisation', "
                f"got '{request.capability}'"
            )
        if request.algorithm not in OPTIMISATION_ALGORITHMS:
            raise EngineValidationError(
                f"Unsupported optimisation algorithm '{request.algorithm}'. "
                f"Supported: {', '.join(OPTIMISATION_ALGORITHMS)}"
            )

        inputs = request.inputs
        if request.algorithm == "troef_lec_dispatch":
            self._validate_lec_inputs(inputs)
        else:
            self._validate_sizing_inputs(inputs)

    def _validate_lec_inputs(self, inputs: dict[str, Any]) -> None:
        raw_buildings = inputs.get("buildings")
        if not isinstance(raw_buildings, list) or len(raw_buildings) == 0:
            raise EngineValidationError(
                "Input 'buildings' must be a non-empty list of building profiles"
            )
        buildings = [
            _parse_building_input(item, idx) for idx, item in enumerate(raw_buildings)
        ]

        raw_topology = inputs.get("topology")
        if not isinstance(raw_topology, list) or len(raw_topology) == 0:
            raise EngineValidationError(
                "Input 'topology' must be a non-empty list of bus topology definitions"
            )
        for idx, row in enumerate(raw_topology):
            _parse_topology_row(row, idx)

        horizon_hours = inputs.get("horizon_hours")
        if horizon_hours is not None:
            if (
                isinstance(horizon_hours, bool)
                or not isinstance(horizon_hours, int)
                or horizon_hours <= 0
            ):
                raise EngineValidationError(
                    "Input 'horizon_hours' must be a positive int"
                )
        else:
            inferred = max(max(len(b.demand_kw), len(b.pv_kw)) for b in buildings)
            if inferred <= 0:
                raise EngineValidationError(
                    "Buildings must provide non-empty 'demand_kw' or 'pv_kw' series"
                )

        for scale_key in (
            "ps_limit_scale",
            "pv_scale",
            "pd_scale",
            "ec_scale",
            "pess_limit_scale",
            "pess_ramp_scale",
            "ratio_bess_used",
        ):
            if inputs.get(scale_key) is not None:
                _check_finite_number(inputs[scale_key], scale_key, min_value=0.0)

        if inputs.get("default_price_eur_kwh") is not None:
            _check_finite_number(
                inputs["default_price_eur_kwh"], "default_price_eur_kwh"
            )
        if inputs.get("default_co2_factor_kg_kwh") is not None:
            _check_finite_number(
                inputs["default_co2_factor_kg_kwh"],
                "default_co2_factor_kg_kwh",
                min_value=0.0,
            )

    def _validate_sizing_inputs(self, inputs: dict[str, Any]) -> None:
        if "annual_electricity_kwh" not in inputs:
            raise EngineValidationError(
                "Missing required input 'annual_electricity_kwh'"
            )
        _check_finite_number(
            inputs["annual_electricity_kwh"],
            "annual_electricity_kwh",
            strictly_positive=True,
        )
        if "peak_demand_kw" not in inputs:
            raise EngineValidationError("Missing required input 'peak_demand_kw'")
        _check_finite_number(inputs["peak_demand_kw"], "peak_demand_kw", min_value=0.0)
        if "floor_area_m2" not in inputs:
            raise EngineValidationError("Missing required input 'floor_area_m2'")
        _check_finite_number(
            inputs["floor_area_m2"], "floor_area_m2", strictly_positive=True
        )
        _check_finite_number(
            inputs.get("peak_heating_kw", 0.0), "peak_heating_kw", min_value=0.0
        )
        _check_finite_number(
            inputs.get("roof_area_m2", 200.0), "roof_area_m2", strictly_positive=True
        )
        _check_finite_number(
            inputs.get("discount_rate", 0.05), "discount_rate", min_value=0.0
        )
        _check_finite_number(
            inputs.get("electricity_price_eur_kwh", 0.22),
            "electricity_price_eur_kwh",
            min_value=0.0,
        )
        _check_finite_number(
            inputs.get("solar_yield_kwh_kwp", 950.0),
            "solar_yield_kwh_kwp",
            strictly_positive=True,
        )
        lifetime_years = inputs.get("lifetime_years", 20)
        if (
            isinstance(lifetime_years, bool)
            or not isinstance(lifetime_years, int)
            or lifetime_years <= 0
        ):
            raise EngineValidationError("Input 'lifetime_years' must be a positive int")
        building_type = inputs.get("building_type", "office")
        if not isinstance(building_type, str) or not building_type.strip():
            raise EngineValidationError(
                "Input 'building_type' must be a non-empty string"
            )

    async def run(
        self,
        request: EngineRunRequest,
        progress_cb: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> EngineRunResult:
        job_id = request.job_id or "adhoc-optimisation"

        # Stage 1: validating
        cancel_token.raise_if_cancelled()
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            stage="validating",
            percent=10.0,
            status="running",
            message=f"Validating inputs for {request.algorithm}",
        )
        self.validate_inputs(request)
        cancel_token.raise_if_cancelled()

        if request.algorithm == "troef_lec_dispatch":
            return await self._run_lec_dispatch(
                job_id=job_id,
                request=request,
                progress_cb=progress_cb,
                cancel_token=cancel_token,
            )
        return await self._run_asset_sizing(
            job_id=job_id,
            request=request,
            progress_cb=progress_cb,
            cancel_token=cancel_token,
        )

    async def _run_lec_dispatch(
        self,
        *,
        job_id: str,
        request: EngineRunRequest,
        progress_cb: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> EngineRunResult:
        inputs = request.inputs

        # Stage 2: preparing_lec
        cancel_token.raise_if_cancelled()
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            stage="preparing_lec",
            percent=35.0,
            status="running",
            message="Building Local Energy Community profile and bus topology",
        )
        buildings = [
            _parse_building_input(item, idx)
            for idx, item in enumerate(inputs["buildings"])
        ]
        topology = [
            _parse_topology_row(item, idx)
            for idx, item in enumerate(inputs["topology"])
        ]
        profile = build_lec_profile(
            buildings,
            horizon_hours=inputs.get("horizon_hours"),
            prices_eur_kwh=inputs.get("prices_eur_kwh"),
            co2_factor_kg_kwh=inputs.get("co2_factor_kg_kwh"),
            default_price_eur_kwh=_optional_float(
                inputs, "default_price_eur_kwh", 0.22
            ),
            default_co2_factor_kg_kwh=_optional_float(
                inputs, "default_co2_factor_kg_kwh", 0.389
            ),
        )
        cancel_token.raise_if_cancelled()

        # Stage 3: optimising_dispatch
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            stage="optimising_dispatch",
            percent=70.0,
            status="running",
            message="Optimising LEC battery and grid dispatch across buses",
        )
        dispatch_result = solve_lec_dispatch(
            profile,
            topology,
            ps_limit_scale=_optional_float(inputs, "ps_limit_scale", 1.0),
            pv_scale=_optional_float(inputs, "pv_scale", 1.0),
            pd_scale=_optional_float(inputs, "pd_scale", 1.0),
            ec_scale=_optional_float(inputs, "ec_scale", 1.0),
            pess_limit_scale=_optional_float(inputs, "pess_limit_scale", 1.0),
            pess_ramp_scale=_optional_float(inputs, "pess_ramp_scale", 1.0),
            ratio_bess_used=_optional_float(inputs, "ratio_bess_used", 1.0),
        )
        cancel_token.raise_if_cancelled()

        # Stage 4: computing_kpis
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            stage="computing_kpis",
            percent=90.0,
            status="running",
            message="Computing LEC cost, CO2, self-consumption, and peak KPIs",
        )
        kpis = compute_lec_kpis(dispatch_result)
        dispatch_dict = asdict(dispatch_result)
        series: dict[str, Any] = {
            "ps_imp": dispatch_result.ps_imp,
            "ps_exp": dispatch_result.ps_exp,
            "lec_pv_ori": dispatch_result.lec_pv_ori,
            "lec_pv_actual": dispatch_result.lec_pv_actual,
            "lec_pd_ori": dispatch_result.lec_pd_ori,
            "lec_pd_actual": dispatch_result.lec_pd_actual,
            "lec_pess_ch_sum": dispatch_result.lec_pess_ch_sum,
            "lec_pess_dis_sum": dispatch_result.lec_pess_dis_sum,
            "lec_pess_sum": dispatch_result.lec_pess_sum,
            "p_sc": dispatch_result.p_sc,
            "ph_by_bus": dispatch_result.ph_by_bus,
            "pess_ch_by_bus": dispatch_result.pess_ch_by_bus,
            "pess_dis_by_bus": dispatch_result.pess_dis_by_bus,
            "soc_by_bus": dispatch_result.soc_by_bus,
            "pess_by_bus": dispatch_result.pess_by_bus,
        }
        cancel_token.raise_if_cancelled()

        # Stage 5: completed
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            stage="completed",
            percent=100.0,
            status="completed",
            message="Completed troef_lec_dispatch optimisation",
            metrics_preview=kpis,
        )
        return EngineRunResult(
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            algorithm=request.algorithm,
            status="completed",
            kpis=kpis,
            series=series,
            outputs={"dispatch": dispatch_dict, "kpis": kpis},
        )

    async def _run_asset_sizing(
        self,
        *,
        job_id: str,
        request: EngineRunRequest,
        progress_cb: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> EngineRunResult:
        inputs = request.inputs

        # Stage 2: preparing_lec
        cancel_token.raise_if_cancelled()
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            stage="preparing_lec",
            percent=35.0,
            status="running",
            message="Preparing site demand, roof area, and economic parameters",
        )
        annual_electricity_kwh = float(inputs["annual_electricity_kwh"])
        peak_demand_kw = float(inputs["peak_demand_kw"])
        peak_heating_kw = float(inputs.get("peak_heating_kw", 0.0))
        floor_area_m2 = float(inputs["floor_area_m2"])
        roof_area_m2 = float(inputs.get("roof_area_m2", 200.0))
        building_type = str(inputs.get("building_type", "office"))
        discount_rate = float(inputs.get("discount_rate", 0.05))
        lifetime_years = int(inputs.get("lifetime_years", 20))
        electricity_price = float(inputs.get("electricity_price_eur_kwh", 0.22))
        solar_yield = float(inputs.get("solar_yield_kwh_kwp", 950.0))
        cancel_token.raise_if_cancelled()

        # Stage 3: optimising_dispatch
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            stage="optimising_dispatch",
            percent=70.0,
            status="running",
            message="Computing recommended PV, battery, heat pump, and EV charger sizes",
        )
        solar_kwp = recommend_solar_pv(
            annual_electricity_kwh, roof_area_m2=roof_area_m2
        )
        battery_kwh = recommend_battery(peak_demand_kw, solar_kwp)
        heat_pump_kw = recommend_heat_pump(peak_heating_kw, building_type=building_type)
        ev_chargers = recommend_ev_chargers(floor_area_m2, building_type)
        cancel_token.raise_if_cancelled()

        # Stage 4: computing_kpis
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            stage="computing_kpis",
            percent=90.0,
            status="running",
            message="Computing CAPEX, OPEX, LCOE, NPV, and simple payback metrics",
        )
        pv_annual_energy_kwh = solar_kwp * solar_yield
        pv_capex = calc_capex("solar_pv", solar_kwp)
        pv_opex = calc_annual_opex("solar_pv", solar_kwp)
        pv_lcoe = calc_lcoe(
            "solar_pv",
            solar_kwp,
            pv_annual_energy_kwh,
            discount_rate=discount_rate,
        )

        battery_capex = calc_capex("battery", battery_kwh)
        battery_opex = calc_annual_opex("battery", battery_kwh)

        hp_capex = calc_capex("heat_pump", heat_pump_kw)
        hp_opex = calc_annual_opex("heat_pump", heat_pump_kw)

        ev_capex = calc_capex("ev_charger", float(ev_chargers))
        ev_opex = calc_annual_opex("ev_charger", float(ev_chargers))

        total_capex = pv_capex + battery_capex + hp_capex + ev_capex
        total_opex = pv_opex + battery_opex + hp_opex + ev_opex
        annual_pv_savings = pv_annual_energy_kwh * electricity_price
        pv_npv = calc_npv(
            pv_capex,
            annual_pv_savings,
            pv_opex,
            discount_rate=discount_rate,
            lifetime_years=lifetime_years,
        )
        pv_payback = calc_simple_payback(pv_capex, annual_pv_savings, pv_opex)

        recommendations: dict[str, Any] = {
            "solar_pv_kwp": solar_kwp,
            "battery_kwh": battery_kwh,
            "heat_pump_kw": heat_pump_kw,
            "ev_chargers": ev_chargers,
        }
        economics: dict[str, Any] = {
            "solar_pv_capex_eur": pv_capex,
            "solar_pv_annual_opex_eur": pv_opex,
            "solar_pv_lcoe_eur_kwh": pv_lcoe,
            "solar_pv_npv_eur": pv_npv,
            "solar_pv_payback_years": pv_payback,
            "battery_capex_eur": battery_capex,
            "battery_annual_opex_eur": battery_opex,
            "heat_pump_capex_eur": hp_capex,
            "heat_pump_annual_opex_eur": hp_opex,
            "ev_charger_capex_eur": ev_capex,
            "ev_charger_annual_opex_eur": ev_opex,
            "total_capex_eur": total_capex,
            "total_annual_opex_eur": total_opex,
        }
        kpis: dict[str, Any] = {**recommendations, **economics}
        cancel_token.raise_if_cancelled()

        # Stage 5: completed
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            stage="completed",
            percent=100.0,
            status="completed",
            message="Completed asset_sizing optimisation",
            metrics_preview=recommendations,
        )
        return EngineRunResult(
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="optimisation",
            algorithm=request.algorithm,
            status="completed",
            kpis=kpis,
            series={},
            outputs={"recommendations": recommendations, "economics": economics},
        )
