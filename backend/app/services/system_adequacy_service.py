"""Service orchestration for the System Adequacy Studio.

Wires four pure calculation engines with optional ownership-verified database
environment hydration (kW/kWh -> MW/MWh conversion for regional adequacy & LDES,
kW/kWh preservation for wind curtailment & telemetry integrity):
1. ``resource_adequacy_elcc`` — ENTSO-E ERAA adequacy & portfolio ELCC synergy
2. ``ldes_multiweek_dispatch`` — multi-week Dunkelflaute LDES vs 4h BESS benchmark
3. ``wind_turbine_iec61400`` — IEC 61400 wind farm yield, Jensen wake & Betz audit
4. ``der_telemetry_integrity`` — IEC 62351 / ISO 15118-20 meter physics & CUSUM audit
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType
from app.repositories import asset as asset_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.schemas.system_adequacy import (
    ElccSynergyRequest,
    ElccSynergyResponse,
    EnvironmentHydrationMetadata,
    LdesDunkelflauteRequest,
    LdesDunkelflauteResponse,
    TelemetryIntegrityRequest,
    TelemetryIntegrityResponse,
    WindIec61400Request,
    WindIec61400Response,
)
from app.services.calculations.der_telemetry_integrity import (
    calculate_der_telemetry_integrity,
)
from app.services.calculations.ldes_multiweek_dispatch import (
    calculate_ldes_multiweek_dispatch,
)
from app.services.calculations.resource_adequacy_elcc import (
    calculate_portfolio_elcc_synergy,
    calculate_resource_adequacy,
)
from app.services.calculations.wind_turbine_iec61400 import simulate_wind_farm_yield

_SUPPORTED_ERAA_COUNTRIES: frozenset[str] = frozenset({"NL", "BE", "FR", "DE", "SE"})
_DEFAULT_HYDRATED_BESS_DURATION_H: float = 2.0


class SystemAdequacyServiceError(Exception):
    """Base exception for System Adequacy service errors."""

    status_code: int = 400


class SystemAdequacyNotFoundError(SystemAdequacyServiceError):
    """Raised when a requested environment does not exist or is not owned by the user."""

    status_code: int = 404


class SystemAdequacyValidationError(SystemAdequacyServiceError):
    """Raised when physics or domain validation fails during calculation."""

    status_code: int = 422


@dataclass(frozen=True)
class _HydratedEnvironmentContext:
    environment_id: int
    environment_name: str
    country: str
    solar_pv_kw: float
    solar_pv_mw: float
    battery_power_kw: float
    battery_power_mw: float
    battery_energy_kwh: float
    battery_energy_mwh: float
    transformer_capacity_kw: float | None
    transformer_capacity_mw: float | None
    pv_asset_count: int
    battery_asset_count: int
    lec_count: int

    def to_metadata(self, applied_fields: list[str]) -> EnvironmentHydrationMetadata:
        return EnvironmentHydrationMetadata(
            environment_id=self.environment_id,
            environment_name=self.environment_name,
            country=self.country,
            solar_pv_kw=self.solar_pv_kw,
            solar_pv_mw=self.solar_pv_mw,
            battery_power_kw=self.battery_power_kw,
            battery_power_mw=self.battery_power_mw,
            battery_energy_kwh=self.battery_energy_kwh,
            battery_energy_mwh=self.battery_energy_mwh,
            transformer_capacity_kw=self.transformer_capacity_kw,
            transformer_capacity_mw=self.transformer_capacity_mw,
            pv_asset_count=self.pv_asset_count,
            battery_asset_count=self.battery_asset_count,
            lec_count=self.lec_count,
            applied_fields=applied_fields,
        )


async def _load_environment_context(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
) -> _HydratedEnvironmentContext:
    """Load and aggregate owned environment assets and LEC transformer capacity."""
    env = await environment_repo.get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise SystemAdequacyNotFoundError(f"Environment {environment_id} not found")

    assets = await asset_repo.get_assets(
        db,
        environment_id,
        skip=0,
        limit=1000,
        user_id=user_id,
    )
    lecs = await lec_repo.get_lecs_by_environment(
        db,
        environment_id,
        skip=0,
        limit=1000,
    )

    pv_assets = [a for a in assets if a.asset_type == AssetType.SOLAR_PV]
    battery_assets = [a for a in assets if a.asset_type == AssetType.BATTERY]

    solar_pv_kw = math.fsum(float(a.capacity_kw) for a in pv_assets)
    battery_power_kw = math.fsum(float(a.capacity_kw) for a in battery_assets)
    battery_energy_kwh = math.fsum(
        float(a.storage_kwh)
        for a in battery_assets
        if a.storage_kwh is not None and float(a.storage_kwh) > 0.0
    )

    transformer_values = [
        float(lec.transformer_capacity_kw)
        for lec in lecs
        if lec.transformer_capacity_kw is not None
        and float(lec.transformer_capacity_kw) > 0.0
    ]
    transformer_capacity_kw: float | None = (
        math.fsum(transformer_values) if transformer_values else None
    )

    country_str = (
        env.country.value if hasattr(env.country, "value") else str(env.country)
    )
    return _HydratedEnvironmentContext(
        environment_id=env.id,
        environment_name=env.name,
        country=country_str,
        solar_pv_kw=solar_pv_kw,
        solar_pv_mw=solar_pv_kw / 1000.0,
        battery_power_kw=battery_power_kw,
        battery_power_mw=battery_power_kw / 1000.0,
        battery_energy_kwh=battery_energy_kwh,
        battery_energy_mwh=battery_energy_kwh / 1000.0,
        transformer_capacity_kw=transformer_capacity_kw,
        transformer_capacity_mw=(
            transformer_capacity_kw / 1000.0
            if transformer_capacity_kw is not None
            else None
        ),
        pv_asset_count=len(pv_assets),
        battery_asset_count=len(battery_assets),
        lec_count=len(lecs),
    )


def _synthesize_pv_profile_mw(
    peak_mw: float,
    n_steps: int,
    step_hours: float,
) -> list[float]:
    """Generate a deterministic diurnal clear-sky PV profile peaking at ``peak_mw``."""
    profile: list[float] = []
    for idx in range(n_steps):
        hour_of_day = (idx * step_hours) % 24.0
        if 6.0 <= hour_of_day <= 18.0:
            shape = math.sin(math.pi * (hour_of_day - 6.0) / 12.0)
            profile.append(max(0.0, peak_mw * shape))
        else:
            profile.append(0.0)
    return profile


async def run_elcc_synergy(
    db: AsyncSession,
    *,
    user_id: int,
    request: ElccSynergyRequest,
) -> ElccSynergyResponse:
    """Compute ENTSO-E ERAA baseline/portfolio adequacy and portfolio ELCC synergy."""
    ctx: _HydratedEnvironmentContext | None = None
    applied_fields: list[str] = []
    if request.environment_id is not None:
        ctx = await _load_environment_context(
            db,
            environment_id=request.environment_id,
            user_id=user_id,
        )

    country_code: str
    if request.country_code is not None:
        country_code = request.country_code
    elif ctx is not None and ctx.country in _SUPPORTED_ERAA_COUNTRIES:
        country_code = ctx.country
        applied_fields.append("country_code")
    else:
        country_code = "NL"

    pv_profile_mw = request.pv_profile_mw
    pv_nameplate_mw = request.pv_nameplate_mw
    if pv_profile_mw is None and ctx is not None and ctx.solar_pv_mw > 0.0:
        pv_profile_mw = _synthesize_pv_profile_mw(
            ctx.solar_pv_mw,
            len(request.load_mw),
            request.step_hours,
        )
        pv_nameplate_mw = ctx.solar_pv_mw
        applied_fields.extend(["pv_profile_mw", "pv_nameplate_mw"])

    wind_profile_mw = request.wind_profile_mw
    wind_nameplate_mw = request.wind_nameplate_mw

    bess_dict: dict[str, Any] | None = None
    if request.bess is not None:
        resolved_energy_mwh = (
            request.bess.energy_mwh
            if request.bess.energy_mwh is not None
            else float(request.bess.power_mw)
            * float(request.bess.duration_hours or 0.0)
        )
        # Always pass power_mw + energy_mwh (never duration_hours) to avoid float
        # consistency conflicts in resource_adequacy_elcc._parse_bess.
        bess_dict = {
            "power_mw": float(request.bess.power_mw),
            "energy_mwh": float(resolved_energy_mwh),
            "charge_efficiency": float(request.bess.charge_efficiency),
            "discharge_efficiency": float(request.bess.discharge_efficiency),
            "initial_soc_fraction": float(request.bess.initial_soc_fraction),
        }
    elif ctx is not None and ctx.battery_power_mw > 0.0:
        hydrated_energy_mwh = (
            ctx.battery_energy_mwh
            if ctx.battery_energy_mwh > 0.0
            else ctx.battery_power_mw * _DEFAULT_HYDRATED_BESS_DURATION_H
        )
        bess_dict = {
            "power_mw": ctx.battery_power_mw,
            "energy_mwh": hydrated_energy_mwh,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "initial_soc_fraction": 0.5,
        }
        applied_fields.append("bess")

    component_count = (
        int(pv_profile_mw is not None)
        + int(wind_profile_mw is not None)
        + int(bess_dict is not None)
    )
    if component_count < 2:
        raise SystemAdequacyValidationError(
            "Portfolio synergy requires at least two of 'pv_profile_mw', "
            "'wind_profile_mw', and 'bess' (including hydrated environment assets)"
        )

    units_payload = [unit.model_dump(exclude_none=True) for unit in request.units]

    synergy_params: dict[str, Any] = {
        "load_mw": list(request.load_mw),
        "units": units_payload,
        "step_hours": request.step_hours,
        "metric": request.metric,
        "dispatch_mode": request.dispatch_mode,
    }
    if request.target_lole_hours is not None:
        synergy_params["target_lole_hours"] = request.target_lole_hours
    if pv_profile_mw is not None:
        synergy_params["pv_profile_mw"] = list(pv_profile_mw)
        if pv_nameplate_mw is not None:
            synergy_params["pv_nameplate_mw"] = pv_nameplate_mw
    if wind_profile_mw is not None:
        synergy_params["wind_profile_mw"] = list(wind_profile_mw)
        if wind_nameplate_mw is not None:
            synergy_params["wind_nameplate_mw"] = wind_nameplate_mw
    if bess_dict is not None:
        synergy_params["bess"] = bess_dict

    base_adequacy_params: dict[str, Any] = {
        "load_mw": list(request.load_mw),
        "units": units_payload,
        "step_hours": request.step_hours,
        "country_code": country_code,
        "voll_eur_per_mwh": request.voll_eur_per_mwh,
        "include_timeseries": True,
    }
    if request.reliability_standard_lole_hours is not None:
        base_adequacy_params["reliability_standard_lole_hours"] = (
            request.reliability_standard_lole_hours
        )

    portfolio_adequacy_params: dict[str, Any] = dict(base_adequacy_params)
    portfolio_adequacy_params["dispatch_mode"] = request.dispatch_mode
    if pv_profile_mw is not None:
        portfolio_adequacy_params["pv_profile_mw"] = list(pv_profile_mw)
    if wind_profile_mw is not None:
        portfolio_adequacy_params["wind_profile_mw"] = list(wind_profile_mw)
    if bess_dict is not None:
        portfolio_adequacy_params["bess"] = bess_dict

    try:
        synergy = calculate_portfolio_elcc_synergy(synergy_params)
        baseline_adequacy = calculate_resource_adequacy(base_adequacy_params)
        portfolio_adequacy = calculate_resource_adequacy(portfolio_adequacy_params)
    except ValueError as exc:
        raise SystemAdequacyValidationError(str(exc)) from exc

    lole_reduction_hours = float(baseline_adequacy["lole_hours"]) - float(
        portfolio_adequacy["lole_hours"]
    )
    eens_reduction_mwh = float(baseline_adequacy["eens_mwh"]) - float(
        portfolio_adequacy["eens_mwh"]
    )
    voll_risk_cost_savings_eur = float(baseline_adequacy["voll_risk_cost_eur"]) - float(
        portfolio_adequacy["voll_risk_cost_eur"]
    )

    return ElccSynergyResponse(
        metric=str(synergy["metric"]),
        standalone_elcc_mw=dict(synergy["standalone_elcc_mw"]),
        standalone_elcc_pct=dict(synergy["standalone_elcc_pct"]),
        standalone_nameplate_mw=dict(synergy["standalone_nameplate_mw"]),
        sum_standalone_elcc_mw=float(synergy["sum_standalone_elcc_mw"]),
        portfolio_elcc_mw=float(synergy["portfolio_elcc_mw"]),
        portfolio_nameplate_mw=float(synergy["portfolio_nameplate_mw"]),
        portfolio_elcc_pct=float(synergy["portfolio_elcc_pct"]),
        synergy_bonus_mw=float(synergy["synergy_bonus_mw"]),
        synergy_bonus_pct_of_standalone=float(
            synergy["synergy_bonus_pct_of_standalone"]
        ),
        synergy_bonus_pct_of_nameplate=float(synergy["synergy_bonus_pct_of_nameplate"]),
        baseline_adequacy=baseline_adequacy,
        portfolio_adequacy=portfolio_adequacy,
        lole_reduction_hours=lole_reduction_hours,
        eens_reduction_mwh=eens_reduction_mwh,
        voll_risk_cost_savings_eur=voll_risk_cost_savings_eur,
        hydrated_from_environment=(
            ctx.to_metadata(applied_fields) if ctx is not None else None
        ),
    )


async def run_ldes_dunkelflaute(
    db: AsyncSession,
    *,
    user_id: int,
    request: LdesDunkelflauteRequest,
) -> LdesDunkelflauteResponse:
    """Run exact multi-week LDES arbitrage & Dunkelflaute dispatch vs 4h BESS."""
    ctx: _HydratedEnvironmentContext | None = None
    applied_fields: list[str] = []
    if request.environment_id is not None:
        ctx = await _load_environment_context(
            db,
            environment_id=request.environment_id,
            user_id=user_id,
        )

    grid_import_limit_mw = request.grid_import_limit_mw
    if (
        grid_import_limit_mw is None
        and ctx is not None
        and ctx.transformer_capacity_mw is not None
        and ctx.transformer_capacity_mw > 0.0
        and request.net_load_mw is not None
        and request.voll_eur_per_mwh >= max(request.prices_eur_per_mwh)
    ):
        grid_import_limit_mw = ctx.transformer_capacity_mw
        applied_fields.append("grid_import_limit_mw")

    params: dict[str, Any] = {
        "technology": request.technology,
        "prices_eur_per_mwh": list(request.prices_eur_per_mwh),
        "voll_eur_per_mwh": request.voll_eur_per_mwh,
        "dt_hours": request.dt_hours,
        "p_charge_max_mw": request.p_charge_max_mw,
        "p_discharge_max_mw": request.p_discharge_max_mw,
        "initial_soc_fraction": request.initial_soc_fraction,
        "min_soc_fraction": request.min_soc_fraction,
        "max_soc_fraction": request.max_soc_fraction,
        "enforce_terminal_soc": request.enforce_terminal_soc,
        "compare_4h_bess": request.compare_4h_bess,
        "include_timeseries": request.include_timeseries,
    }
    if request.net_load_mw is not None:
        params["net_load_mw"] = list(request.net_load_mw)
    if grid_import_limit_mw is not None:
        params["grid_import_limit_mw"] = grid_import_limit_mw

    optional_tech_fields: tuple[tuple[str, float | None], ...]
    if request.technology == "phs":
        optional_tech_fields = (
            ("volume_max_m3", request.volume_max_m3),
            ("head_min_m", request.head_min_m),
            ("head_max_m", request.head_max_m),
            ("eta_pump", request.eta_pump),
            ("eta_turbine", request.eta_turbine),
            ("inflow_m3_per_h", request.inflow_m3_per_h),
        )
    elif request.technology == "acaes":
        optional_tech_fields = (
            ("cavern_volume_m3", request.cavern_volume_m3),
            ("p_min_bar", request.p_min_bar),
            ("p_max_bar", request.p_max_bar),
            ("p_ambient_bar", request.p_ambient_bar),
            ("eta_compressor", request.eta_compressor),
            ("eta_expander", request.eta_expander),
            ("eta_tes", request.eta_tes),
        )
    else:
        # Prefer energy_capacity_mwh when both are provided (consistency already verified).
        optional_tech_fields = (
            ("energy_capacity_mwh", request.energy_capacity_mwh),
            (
                "duration_h",
                None if request.energy_capacity_mwh is not None else request.duration_h,
            ),
            ("eta_charge", request.eta_charge),
            ("eta_discharge", request.eta_discharge),
        )

    for key, value in optional_tech_fields:
        if value is not None:
            params[key] = value

    if request.self_discharge_rate_per_h is not None:
        params["self_discharge_rate_per_h"] = request.self_discharge_rate_per_h
    if request.vom_eur_per_kwh is not None:
        params["vom_eur_per_kwh"] = request.vom_eur_per_kwh

    try:
        result = calculate_ldes_multiweek_dispatch(params)
    except ValueError as exc:
        raise SystemAdequacyValidationError(str(exc)) from exc

    return LdesDunkelflauteResponse(
        **result,
        hydrated_from_environment=(
            ctx.to_metadata(applied_fields) if ctx is not None else None
        ),
    )


async def run_wind_iec61400(
    db: AsyncSession,
    *,
    user_id: int,
    request: WindIec61400Request,
) -> WindIec61400Response:
    """Run IEC 61400 wind farm yield simulation with wake, curtailment, and Betz audit."""
    ctx: _HydratedEnvironmentContext | None = None
    applied_fields: list[str] = []
    if request.environment_id is not None:
        ctx = await _load_environment_context(
            db,
            environment_id=request.environment_id,
            user_id=user_id,
        )

    curtailment_limit_kw = request.curtailment_limit_kw
    if (
        curtailment_limit_kw is None
        and request.curtailment_limits_kw is None
        and ctx is not None
        and ctx.transformer_capacity_kw is not None
        and ctx.transformer_capacity_kw > 0.0
    ):
        curtailment_limit_kw = ctx.transformer_capacity_kw
        applied_fields.append("curtailment_limit_kw")

    payload: dict[str, Any] = {
        "wind_speeds_m_s": list(request.wind_speeds_m_s),
        "power_curve": [(float(v), float(p)) for v, p in request.power_curve],
        "timestep_hours": request.timestep_hours,
        "turbine_count": request.turbine_count,
        "include_timeseries": request.include_timeseries,
    }
    if request.rated_power_kw is not None:
        payload["rated_power_kw"] = request.rated_power_kw
    if request.cut_in_speed_m_s is not None:
        payload["cut_in_speed_m_s"] = request.cut_in_speed_m_s
    if request.cut_out_speed_m_s is not None:
        payload["cut_out_speed_m_s"] = request.cut_out_speed_m_s
    if request.rotor_diameter_m is not None:
        payload["rotor_diameter_m"] = request.rotor_diameter_m
    if request.shear is not None:
        payload["shear"] = request.shear.model_dump(exclude_none=True)
    if request.air_density is not None:
        payload["air_density"] = request.air_density.model_dump(exclude_none=True)
    if request.jensen_wake is not None:
        payload["jensen_wake"] = request.jensen_wake.model_dump(exclude_none=True)
    if request.wake_loss_factor is not None:
        payload["wake_loss_factor"] = request.wake_loss_factor
    if curtailment_limit_kw is not None:
        payload["curtailment_limit_kw"] = curtailment_limit_kw
    if request.curtailment_limits_kw is not None:
        payload["curtailment_limits_kw"] = list(request.curtailment_limits_kw)

    try:
        result = simulate_wind_farm_yield(payload)
    except ValueError as exc:
        raise SystemAdequacyValidationError(str(exc)) from exc

    return WindIec61400Response(
        **result,
        hydrated_from_environment=(
            ctx.to_metadata(applied_fields) if ctx is not None else None
        ),
    )


async def run_telemetry_integrity(
    db: AsyncSession,
    *,
    user_id: int,
    request: TelemetryIntegrityRequest,
) -> TelemetryIntegrityResponse:
    """Run pre-study IEC 62351 / ISO 15118-20 DER telemetry physics & CUSUM audit."""
    ctx: _HydratedEnvironmentContext | None = None
    applied_fields: list[str] = []
    if request.environment_id is not None:
        ctx = await _load_environment_context(
            db,
            environment_id=request.environment_id,
            user_id=user_id,
        )

    p_pv_max_kw = request.p_pv_max_kw
    p_bess_ch_max_kw = request.p_bess_ch_max_kw
    p_bess_dis_max_kw = request.p_bess_dis_max_kw
    p_grid_max_kw = request.p_grid_max_kw
    soc_max_kwh = request.soc_max_kwh

    if ctx is not None:
        if p_pv_max_kw is None and ctx.solar_pv_kw > 0.0:
            p_pv_max_kw = ctx.solar_pv_kw
            applied_fields.append("p_pv_max_kw")
        if p_bess_ch_max_kw is None and ctx.battery_power_kw > 0.0:
            p_bess_ch_max_kw = ctx.battery_power_kw
            applied_fields.append("p_bess_ch_max_kw")
        if p_bess_dis_max_kw is None and ctx.battery_power_kw > 0.0:
            p_bess_dis_max_kw = ctx.battery_power_kw
            applied_fields.append("p_bess_dis_max_kw")
        if (
            soc_max_kwh is None
            and ctx.battery_energy_kwh > 0.0
            and (
                request.soc_min_kwh is None
                or ctx.battery_energy_kwh >= request.soc_min_kwh
            )
        ):
            soc_max_kwh = ctx.battery_energy_kwh
            applied_fields.append("soc_max_kwh")
        if (
            p_grid_max_kw is None
            and ctx.transformer_capacity_kw is not None
            and ctx.transformer_capacity_kw > 0.0
        ):
            p_grid_max_kw = ctx.transformer_capacity_kw
            applied_fields.append("p_grid_max_kw")

    params: dict[str, Any] = {
        "p_grid_kw": list(request.p_grid_kw),
        "p_load_kw": list(request.p_load_kw),
        "dt_hours": request.dt_hours,
        "sigma_kcl_kw": request.sigma_kcl_kw,
        "sigma_soc_kwh": request.sigma_soc_kwh,
        "eta_ch": request.eta_ch,
        "eta_dis": request.eta_dis,
        "alpha": request.alpha,
        "k_slack": request.k_slack,
        "h_threshold": request.h_threshold,
        "cusum_reset_on_alarm": request.cusum_reset_on_alarm,
    }
    optional_series: tuple[tuple[str, list[float] | None], ...] = (
        ("p_pv_kw", request.p_pv_kw),
        ("p_bess_ch_kw", request.p_bess_ch_kw),
        ("p_bess_dis_kw", request.p_bess_dis_kw),
        ("p_ev_ch_kw", request.p_ev_ch_kw),
        ("p_ev_v2g_kw", request.p_ev_v2g_kw),
        ("e_bess_kwh", request.e_bess_kwh),
        ("timestamps_s", request.timestamps_s),
    )
    for key, seq in optional_series:
        if seq is not None:
            params[key] = list(seq)

    # Guard der_telemetry_integrity.py:612 — never pass e_bess_init_kwh without e_bess_kwh.
    if request.e_bess_kwh is not None and request.e_bess_init_kwh is not None:
        params["e_bess_init_kwh"] = request.e_bess_init_kwh

    optional_bounds: tuple[tuple[str, float | None], ...] = (
        ("p_pv_max_kw", p_pv_max_kw),
        ("p_bess_ch_max_kw", p_bess_ch_max_kw),
        ("p_bess_dis_max_kw", p_bess_dis_max_kw),
        ("p_grid_max_kw", p_grid_max_kw),
        ("soc_min_kwh", request.soc_min_kwh),
        ("soc_max_kwh", soc_max_kwh),
    )
    for key, val in optional_bounds:
        if val is not None:
            params[key] = val

    if request.ground_truth_anomaly_mask is not None:
        params["ground_truth_anomaly_mask"] = list(request.ground_truth_anomaly_mask)

    try:
        result = calculate_der_telemetry_integrity(params)
    except ValueError as exc:
        raise SystemAdequacyValidationError(str(exc)) from exc

    return TelemetryIntegrityResponse(
        **result,
        hydrated_from_environment=(
            ctx.to_metadata(applied_fields) if ctx is not None else None
        ),
    )
