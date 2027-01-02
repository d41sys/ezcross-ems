"""Business-logic service for the unified Research Analytics Studio (P11/P13/P15/P16/P17/P19)."""

from __future__ import annotations

import math
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.environment import Environment
from app.models.simulation import Simulation
from app.models.user import User
from app.repositories.simulation import get_simulation
from app.schemas.research_analytics import (
    AnalyticsCatalogResponse,
    AnalyticsModuleCatalogItem,
    BatteryDegradationRequest,
    BatteryDegradationResponse,
    CapacitySweepRequest,
    CapacitySweepResponse,
    CarbonAccountingRequest,
    CarbonAccountingResponse,
    ConformalPriceForecastRequest,
    ConformalPriceForecastResponse,
    IpmvpMvRequest,
    IpmvpMvResponse,
    OpenAdrDrRequest,
    OpenAdrDrResponse,
)
from app.services.calculations.battery_degradation import evaluate_battery_degradation
from app.services.calculations.capacity_sweep import compute_capacity_sweep_grid
from app.services.calculations.carbon_accounting import evaluate_carbon_accounting
from app.services.calculations.conformal_price_forecast import (
    calculate_conformal_price_forecast,
)
from app.services.calculations.ipmvp_mv_enpi import evaluate_ipmvp_mv_study
from app.services.calculations.openadr3_dr import evaluate_openadr3_dr_study

_ANALYTICS_CATALOG: tuple[AnalyticsModuleCatalogItem, ...] = (
    AnalyticsModuleCatalogItem(
        code="P11",
        slug="carbon",
        title="Time-Resolved Carbon Accounting",
        endpoint="/api/v1/analytics/carbon",
        standards=[
            "GHG Protocol Scope 2 Guidance (2015)",
            "EnergyTag 24/7 CFE Standard",
            "Consequential MEF Accounting",
            "ISO 14040 / IEC 62933-5-2",
        ],
        description=(
            "Dual Scope 2 location vs market-based accounting, 24/7 hourly CFE matching, "
            "marginal emissions flexibility deltas, and optional lifecycle carbon payback."
        ),
        supports_simulation_input=True,
    ),
    AnalyticsModuleCatalogItem(
        code="P13",
        slug="battery-degradation",
        title="Battery Degradation & LCOS Wear Cost",
        endpoint="/api/v1/analytics/battery-degradation",
        standards=[
            "ASTM E1049-85 Rainflow Counting",
            "Arrhenius Thermal Aging",
            "Miner Linear Damage Accumulation",
            "Discounted LCOS",
        ],
        description=(
            "Rainflow cycle extraction, dual calendar + cycle SoH fade modeling, "
            "marginal cycling wear cost (EUR/MWh), and discounted LCOS trajectory."
        ),
        supports_simulation_input=True,
    ),
    AnalyticsModuleCatalogItem(
        code="P15",
        slug="capacity-sweep",
        title="Capacity Sweep & Sensitivity Grid",
        endpoint="/api/v1/analytics/capacity-sweep",
        standards=[
            "2D PV x BESS Parametric Sizing",
            "Discounted Cash Flow / NPV",
            "One-at-a-Time Tornado Sensitivity",
        ],
        description=(
            "Sweeps PV (kWp) x BESS (kWh) sizing combinations against site load and tariffs "
            "to map annualized total cost, payback, self-sufficiency, peak import, and tornado bounds."
        ),
        supports_simulation_input=False,
    ),
    AnalyticsModuleCatalogItem(
        code="P16",
        slug="conformal-price-forecast",
        title="Conformal Day-Ahead Price Forecasting",
        endpoint="/api/v1/analytics/conformal-price-forecast",
        standards=[
            "Split Conformal Prediction (Romano et al. 2019)",
            "Adaptive Conformal Inference (Gibbs & Candes 2021)",
            "Weighted Rolling Conformal (Tibshirani et al. 2019)",
        ],
        description=(
            "Distribution-free day-ahead electricity price prediction intervals with empirical "
            "coverage diagnostics and conservative BESS arbitrage risk bands."
        ),
        supports_simulation_input=False,
    ),
    AnalyticsModuleCatalogItem(
        code="P17",
        slug="ipmvp-mv",
        title="Weather-Normalised IPMVP M&V & EnPI",
        endpoint="/api/v1/analytics/ipmvp-mv",
        standards=[
            "ASHRAE Guideline 14-2014",
            "IPMVP Option C (Whole Facility)",
            "ISO 50001 / ISO 50006 EnPI & CUSUM",
        ],
        description=(
            "Change-point weather-normalised regression (2P/3P/5P), ASHRAE 14 CV(RMSE)/NMBE/FSU "
            "compliance checks, EnPI benchmarking, and CUSUM drift detection."
        ),
        supports_simulation_input=False,
    ),
    AnalyticsModuleCatalogItem(
        code="P19",
        slug="dr-event",
        title="OpenADR 3.0 DR Event Simulator & CBL Settlement",
        endpoint="/api/v1/analytics/dr-event",
        standards=[
            "OpenADR 3.0 Event & REPORT Specification",
            "Dynamic Operating Envelopes (DOE)",
            "PJM / NAESB / IPMVP High-X-of-Y CBL",
        ],
        description=(
            "Resolves OpenADR 3.0 events and DOE limits, constructs High-X-of-Y Customer Baseline "
            "Load with same-day adjustment, and settles verified curtailment payouts."
        ),
        supports_simulation_input=False,
    ),
)


def _coerce_non_negative_float(raw: Any, default: float = 0.0) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return default
    val = float(raw)
    if not math.isfinite(val) or val < 0.0:
        return default
    return val


def _extract_carbon_profiles_from_simulation(
    sim: Simulation,
    *,
    interval_minutes: float,
) -> tuple[dict[str, list[float]], dict[str, list[float]]]:
    """Build baseline & controlled carbon profiles from a persisted simulation's dispatch."""
    dispatch = sim.dispatch
    if not isinstance(dispatch, list) or len(dispatch) == 0:
        raise ValueError(
            f"Simulation {sim.id} does not contain dispatch time-series rows"
        )

    dt_hours = interval_minutes / 60.0
    demand_kwh: list[float] = []
    controlled_import_kwh: list[float] = []
    controlled_export_kwh: list[float] = []
    self_consumed_cfe_kwh: list[float] = []

    for row in dispatch:
        if not isinstance(row, dict):
            raise ValueError(f"Simulation {sim.id} has malformed dispatch rows")
        grid_imp_kw = _coerce_non_negative_float(
            row.get("grid_import_kw", row.get("grid_import", 0.0))
        )
        grid_exp_kw = _coerce_non_negative_float(
            row.get("grid_export_kw", row.get("grid_export", 0.0))
        )
        pv_kw = _coerce_non_negative_float(row.get("pv_kw", row.get("pv", 0.0)))
        batt_ch_kw = _coerce_non_negative_float(row.get("battery_charge_kw", 0.0))
        batt_dis_kw = _coerce_non_negative_float(row.get("battery_discharge_kw", 0.0))

        raw_demand = row.get("demand_kw", row.get("load_kw"))
        if raw_demand is not None and not isinstance(raw_demand, bool):
            demand_kw = _coerce_non_negative_float(raw_demand)
        else:
            demand_kw = max(
                0.0,
                grid_imp_kw + pv_kw + batt_dis_kw - batt_ch_kw - grid_exp_kw,
            )

        self_cfe_kw = max(0.0, min(demand_kw, pv_kw - grid_exp_kw))
        demand_kwh.append(demand_kw * dt_hours)
        controlled_import_kwh.append(grid_imp_kw * dt_hours)
        controlled_export_kwh.append(grid_exp_kw * dt_hours)
        self_consumed_cfe_kwh.append(self_cfe_kw * dt_hours)

    n = len(demand_kwh)
    baseline = {
        "demand_kwh": demand_kwh,
        "grid_import_kwh": list(demand_kwh),
        "grid_export_kwh": [0.0] * n,
        "self_consumed_cfe_kwh": [0.0] * n,
    }
    controlled = {
        "demand_kwh": demand_kwh,
        "grid_import_kwh": controlled_import_kwh,
        "grid_export_kwh": controlled_export_kwh,
        "self_consumed_cfe_kwh": self_consumed_cfe_kwh,
    }
    return baseline, controlled


def _simulated_capacity_kwh(sim: Simulation) -> float | None:
    """What the batteries of a run could hold. Older runs did not keep it."""
    capacity = (sim.kpis or {}).get("battery_capacity_kwh")
    return float(capacity) if isinstance(capacity, (int, float)) and capacity else None


def _extract_soc_series_from_simulation(
    sim: Simulation,
    *,
    capacity_kwh: float,
    dt_hours: float,
) -> list[float]:
    """Extract normalized [0, 1] SoC trajectory from a persisted simulation's dispatch."""
    dispatch = sim.dispatch
    if not isinstance(dispatch, list) or len(dispatch) < 2:
        raise ValueError(
            f"Simulation {sim.id} requires at least 2 dispatch rows for battery degradation"
        )

    raw_socs: list[float] = []
    charge_kws: list[float] = []
    discharge_kws: list[float] = []
    has_soc_key = False

    for row in dispatch:
        if not isinstance(row, dict):
            raise ValueError(f"Simulation {sim.id} has malformed dispatch rows")
        if "battery_soc" in row and row["battery_soc"] is not None:
            has_soc_key = True
            raw_socs.append(_coerce_non_negative_float(row["battery_soc"]))
        else:
            raw_socs.append(0.0)
        charge_kws.append(_coerce_non_negative_float(row.get("battery_charge_kw", 0.0)))
        discharge_kws.append(
            _coerce_non_negative_float(row.get("battery_discharge_kw", 0.0))
        )

    # A run has the energy in its battery in kWh.
    full = capacity_kwh if max(raw_socs) > 1.0 else 1.0
    has_soc_variation = has_soc_key and (
        max(raw_socs) > 0.0 and (max(raw_socs) - min(raw_socs)) > 1e-9
    )
    if has_soc_variation:
        return [min(1.0, val / full) for val in raw_socs]

    # Fallback: integrate battery charge/discharge power when SoC wasn't recorded.
    if max(charge_kws) > 0.0 or max(discharge_kws) > 0.0:
        soc = 0.5
        integrated: list[float] = [soc]
        for ch_kw, dis_kw in zip(charge_kws, discharge_kws):
            delta_soc = ((ch_kw - dis_kw) * dt_hours) / capacity_kwh
            soc = max(0.0, min(1.0, soc + delta_soc))
            integrated.append(soc)
        return integrated

    if has_soc_key:
        return [min(1.0, val / full) for val in raw_socs]

    raise ValueError(
        f"Simulation {sim.id} dispatch does not contain battery SoC or battery power data"
    )


class ResearchAnalyticsService:
    """Orchestrates tenant ownership verification and pure calculation analytics engines."""

    def get_analytics_catalog(self) -> AnalyticsCatalogResponse:
        """Return metadata for all 6 wired Research Analytics Studio engines."""
        return AnalyticsCatalogResponse(modules=list(_ANALYTICS_CATALOG))

    async def _get_owned_simulation_or_404(
        self,
        db: AsyncSession,
        *,
        simulation_id: int,
        user_id: int,
    ) -> Simulation:
        sim = await get_simulation(db, simulation_id, user_id=user_id)
        if sim is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Simulation {simulation_id} not found",
            )
        return sim

    async def _verify_owned_environment_or_404(
        self,
        db: AsyncSession,
        *,
        environment_id: int,
        user_id: int,
    ) -> Environment:
        result = await db.execute(
            select(Environment).where(
                Environment.id == environment_id,
                Environment.user_id == user_id,
            )
        )
        env = result.scalar_one_or_none()
        if env is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Environment {environment_id} not found",
            )
        return env

    async def run_carbon_accounting(
        self,
        db: AsyncSession,
        *,
        user: User,
        payload: CarbonAccountingRequest,
    ) -> CarbonAccountingResponse:
        """Execute P11 time-resolved Scope 2, 24/7 CFE, and MEF accounting."""
        calc_payload = payload.model_dump(exclude_none=True, exclude={"simulation_id"})
        source_sim_id: int | None = None

        if payload.simulation_id is not None:
            sim = await self._get_owned_simulation_or_404(
                db, simulation_id=payload.simulation_id, user_id=user.id
            )
            source_sim_id = sim.id
            try:
                sim_baseline, sim_controlled = _extract_carbon_profiles_from_simulation(
                    sim, interval_minutes=payload.interval_minutes
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc
            if "baseline" not in calc_payload:
                calc_payload["baseline"] = sim_baseline
            if "controlled" not in calc_payload:
                calc_payload["controlled"] = sim_controlled

        if "baseline" not in calc_payload or "controlled" not in calc_payload:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Provide either simulation_id or both baseline and controlled profiles"
                ),
            )

        try:
            result = evaluate_carbon_accounting(calc_payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        return CarbonAccountingResponse(
            source_simulation_id=source_sim_id,
            **result,
        )

    async def run_battery_degradation(
        self,
        db: AsyncSession,
        *,
        user: User,
        payload: BatteryDegradationRequest,
    ) -> BatteryDegradationResponse:
        """Execute P13 ASTM E1049-85 rainflow degradation & LCOS wear cost."""
        calc_payload = payload.model_dump(exclude_none=True, exclude={"simulation_id"})
        source_sim_id: int | None = None

        if payload.simulation_id is not None:
            sim = await self._get_owned_simulation_or_404(
                db, simulation_id=payload.simulation_id, user_id=user.id
            )
            source_sim_id = sim.id
            if "soc_series" not in calc_payload:
                try:
                    calc_payload["soc_series"] = _extract_soc_series_from_simulation(
                        sim,
                        capacity_kwh=_simulated_capacity_kwh(sim)
                        or payload.capacity_kwh,
                        dt_hours=payload.dt_hours,
                    )
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=str(exc),
                    ) from exc

        if "soc_series" not in calc_payload:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Provide either simulation_id or soc_series",
            )

        try:
            result = evaluate_battery_degradation(calc_payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        return BatteryDegradationResponse(
            source_simulation_id=source_sim_id,
            **result,
        )

    async def run_capacity_sweep(
        self,
        db: AsyncSession,
        *,
        user: User,
        payload: CapacitySweepRequest,
    ) -> CapacitySweepResponse:
        """Execute P15 2D PV x BESS capacity sweep with sensitivity grid."""
        source_env_id: int | None = None
        if payload.environment_id is not None:
            env = await self._verify_owned_environment_or_404(
                db, environment_id=payload.environment_id, user_id=user.id
            )
            source_env_id = env.id

        calc_payload = payload.model_dump(exclude_none=True, exclude={"environment_id"})
        try:
            result = compute_capacity_sweep_grid(calc_payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        return CapacitySweepResponse(
            source_environment_id=source_env_id,
            **result,
        )

    def run_conformal_price_forecast(
        self,
        payload: ConformalPriceForecastRequest,
    ) -> ConformalPriceForecastResponse:
        """Execute P16 distribution-free conformal day-ahead price forecasting."""
        calc_payload = payload.model_dump(exclude_none=True)
        try:
            result = calculate_conformal_price_forecast(calc_payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        return ConformalPriceForecastResponse(**result)

    def run_ipmvp_mv(
        self,
        payload: IpmvpMvRequest,
    ) -> IpmvpMvResponse:
        """Execute P17 weather-normalised IPMVP Option C / ASHRAE 14 / ISO 50001 M&V."""
        calc_payload = payload.model_dump(exclude_none=True)
        try:
            result = evaluate_ipmvp_mv_study(calc_payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        return IpmvpMvResponse(**result)

    def run_openadr_dr_event(
        self,
        payload: OpenAdrDrRequest,
    ) -> OpenAdrDrResponse:
        """Execute P19 OpenADR 3.0 DR event simulator with High-X-of-Y CBL settlement."""
        calc_payload = payload.model_dump(exclude_none=True)
        try:
            result = evaluate_openadr3_dr_study(calc_payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        return OpenAdrDrResponse(**result)


def get_research_analytics_service() -> ResearchAnalyticsService:
    """FastAPI dependency provider for ResearchAnalyticsService."""
    return ResearchAnalyticsService()
