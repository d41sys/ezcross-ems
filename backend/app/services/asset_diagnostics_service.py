"""Service layer for Second-Life BESS, Electro-Thermal TMS, PV IEC 61724 & Site Validation."""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType
from app.models.environment import Environment
from app.models.lec import LEC
from app.schemas.asset_diagnostics import (
    BessThermalPreset,
    BessThermalRequest,
    BessThermalResponse,
    EnvironmentHydrationInfo,
    PvDiagnosticPreset,
    PvIec61724Request,
    PvIec61724Response,
    SecondLifePreset,
    SecondLifeRacksRequest,
    SecondLifeRacksResponse,
    SiteValidationIssue,
    SiteValidationResponse,
)
from app.services.calculations.bess_thermal_management import (
    evaluate_setpoint_tradeoff,
    simulate_bess_thermal_management,
)
from app.services.calculations.pv_performance_iec61724 import (
    compute_faiman_cell_temperature,
    evaluate_pv_performance,
)
from app.services.calculations.second_life_bess_racks import (
    analyze_second_life_bess_racks,
)
from app.services.calculations.site_validation import validate_site_model


class AssetDiagnosticsError(Exception):
    """Domain error surfaced cleanly as an HTTP status code by the endpoint layer."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# ---------------------------------------------------------------------------
# Sample scenario generators (explicitly marked `is_sample_data=True` in API)
# ---------------------------------------------------------------------------


def _build_diurnal_prices(n_steps: int, *, low: float, peak: float) -> list[float]:
    """Generate a smooth European day-ahead price curve (EUR/MWh)."""
    prices: list[float] = []
    for t in range(n_steps):
        hour = t % 24
        # Overnight trough around 03:00, morning bump around 09:00, evening peak around 19:00
        morning = 0.42 * math.exp(-0.5 * ((hour - 9.0) / 2.6) ** 2)
        evening = 1.00 * math.exp(-0.5 * ((hour - 19.0) / 2.5) ** 2)
        midday_dip = -0.22 * math.exp(-0.5 * ((hour - 13.5) / 2.0) ** 2)
        level = max(0.0, min(1.0, 0.12 + morning + evening + midday_dip))
        prices.append(round(low + (peak - low) * level, 2))
    return prices


def _build_second_life_preset(
    preset: SecondLifePreset,
) -> tuple[list[dict[str, Any]], int, list[float]]:
    """Build deterministic retired EV module pools and tariff series for presets."""
    if preset == "mixed_ev_fleet_800kwh":
        # 16 qualifying modules (SOH 0.65..0.89) interleaved + 2 below-threshold modules
        sohs = [
            0.89,
            0.66,
            0.84,
            0.70,
            0.88,
            0.65,
            0.81,
            0.73,
            0.86,
            0.68,
            0.79,
            0.75,
            0.85,
            0.67,
            0.82,
            0.72,
            0.57,
            0.55,
        ]
        modules = [
            {
                "module_id": f"ev-fleet-{idx + 1:02d}",
                "nominal_capacity_kwh": 64.0,
                "soh": soh,
                "internal_resistance_ohm": round(0.018 + (1.0 - soh) * 0.095, 5),
                "nominal_voltage_v": 400.0,
                "cycle_count": round((1.0 - soh) * 4200.0, 1),
                "chemistry": "NMC",
            }
            for idx, soh in enumerate(sohs)
        ]
        prices = _build_diurnal_prices(24, low=32.0, peak=165.0)
        return modules, 4, prices

    # Default: Bengtsfors Energy Park ~3.5 MWh retired EV pack synthesis (42 modules: 40 qualified + 2 rejected)
    qual_sohs = [
        0.91,
        0.65,
        0.86,
        0.71,
        0.89,
        0.64,
        0.83,
        0.74,
        0.90,
        0.67,
        0.85,
        0.72,
        0.88,
        0.66,
        0.82,
        0.75,
        0.87,
        0.69,
        0.80,
        0.76,
        0.91,
        0.68,
        0.84,
        0.73,
        0.89,
        0.65,
        0.81,
        0.77,
        0.86,
        0.70,
        0.79,
        0.74,
        0.88,
        0.66,
        0.83,
        0.75,
        0.85,
        0.71,
        0.78,
        0.76,
    ]
    rejected_sohs = [0.58, 0.54]
    all_sohs = qual_sohs + rejected_sohs
    modules = [
        {
            "module_id": f"bgp-ev-{idx + 1:02d}",
            "nominal_capacity_kwh": 112.5,
            "soh": soh,
            "internal_resistance_ohm": round(0.014 + (1.0 - soh) * 0.085, 5),
            "nominal_voltage_v": 400.0,
            "cycle_count": round((1.0 - soh) * 4500.0, 1),
            "chemistry": "NMC",
        }
        for idx, soh in enumerate(all_sohs)
    ]
    prices = _build_diurnal_prices(48, low=26.0, peak=158.0)
    return modules, 4, prices


def _build_bess_thermal_preset(
    preset: BessThermalPreset,
) -> dict[str, Any]:
    """Build deterministic 48h electro-thermal scenario inputs."""
    n_steps = 48
    if preset == "nordic_winter_lfp":
        prices = _build_diurnal_prices(n_steps, low=35.0, peak=175.0)
        t_amb = [
            round(-8.0 + 4.5 * math.sin(2.0 * math.pi * (t - 9) / 24.0), 2)
            for t in range(n_steps)
        ]
        solar = [
            round(max(0.0, 220.0 * math.sin(math.pi * ((t % 24) - 9) / 6.0)), 1)
            if 9 <= (t % 24) <= 15
            else 0.0
            for t in range(n_steps)
        ]
        bess_kw = [
            -650.0
            if (t % 24) in (1, 2, 3, 4)
            else 700.0
            if (t % 24) in (17, 18, 19, 20)
            else 0.0
            for t in range(n_steps)
        ]
        return {
            "prices_eur_per_mwh": prices,
            "t_ambient_c": t_amb,
            "solar_irradiance_w_m2": solar,
            "bess_power_kw": bess_kw,
            "energy_capacity_kwh": 2000.0,
        }

    if preset == "hot_continental_nmc":
        prices = _build_diurnal_prices(n_steps, low=24.0, peak=210.0)
        t_amb = [
            round(30.0 + 7.5 * math.sin(2.0 * math.pi * (t - 9) / 24.0), 2)
            for t in range(n_steps)
        ]
        solar = [
            round(max(0.0, 920.0 * math.sin(math.pi * ((t % 24) - 6) / 13.0)), 1)
            if 6 <= (t % 24) <= 19
            else 0.0
            for t in range(n_steps)
        ]
        bess_kw = [
            -800.0
            if (t % 24) in (1, 2, 3, 12, 13)
            else 900.0
            if (t % 24) in (17, 18, 19, 20)
            else 0.0
            for t in range(n_steps)
        ]
        return {
            "prices_eur_per_mwh": prices,
            "t_ambient_c": t_amb,
            "solar_irradiance_w_m2": solar,
            "bess_power_kw": bess_kw,
            "energy_capacity_kwh": 2000.0,
        }

    # Default: summer_peak_lfp (NL/BE summer heatwave)
    prices = _build_diurnal_prices(n_steps, low=22.0, peak=192.0)
    t_amb = [
        round(26.5 + 7.5 * math.sin(2.0 * math.pi * (t - 9) / 24.0), 2)
        for t in range(n_steps)
    ]
    solar = [
        round(max(0.0, 860.0 * math.sin(math.pi * ((t % 24) - 6) / 13.0)), 1)
        if 6 <= (t % 24) <= 19
        else 0.0
        for t in range(n_steps)
    ]
    bess_kw = [
        -750.0
        if (t % 24) in (1, 2, 3, 12, 13)
        else 850.0
        if (t % 24) in (17, 18, 19, 20)
        else 0.0
        for t in range(n_steps)
    ]
    return {
        "prices_eur_per_mwh": prices,
        "t_ambient_c": t_amb,
        "solar_irradiance_w_m2": solar,
        "bess_power_kw": bess_kw,
        "energy_capacity_kwh": 2000.0,
    }


def _build_pv_preset(
    preset: PvDiagnosticPreset,
    *,
    p0_kwp: float,
    nominal_pr: float,
    u0: float,
    u1: float,
    gamma_per_c: float,
    inverter_ac_rated_kw: float | None,
) -> dict[str, Any]:
    """Generate a 48h synthetic PV irradiance & measured AC series for the requested fault mode."""
    n_steps = 48
    poa: list[float] = []
    t_amb: list[float] = []
    wind: list[float] = []

    for t in range(n_steps):
        hour = t % 24
        if 6 <= hour <= 19:
            # Smooth clear-sky bell peaking at ~920 W/m^2 at solar noon
            sin_val = max(0.0, math.sin(math.pi * (hour - 6.0) / 13.0))
            g = 920.0 * (sin_val**1.15)
        else:
            g = 0.0
        poa.append(round(max(0.0, g), 2))
        t_amb.append(
            round(19.5 + 6.5 * math.sin(2.0 * math.pi * (hour - 9.0) / 24.0), 2)
        )
        wind.append(round(2.4 + 1.1 * math.sin(2.0 * math.pi * (hour - 6.0) / 24.0), 2))

    faiman = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "u0": u0,
            "u1": u1,
            "gamma_per_c": gamma_per_c,
        }
    )
    f_temp: list[float] = faiman["thermal_derating_factor"]
    expected_ac_kw = [
        p0_kwp * (g / 1000.0) * ft * nominal_pr for g, ft in zip(poa, f_temp)
    ]

    daytime_indices = [idx for idx, g in enumerate(poa) if g >= 100.0]
    n_day = max(1, len(daytime_indices))

    if preset == "inverter_clipping":
        rated_kw = (
            inverter_ac_rated_kw
            if inverter_ac_rated_kw is not None
            else round(p0_kwp * 0.60, 2)
        )
        measured_ac_kw = [round(min(p, rated_kw), 3) for p in expected_ac_kw]
    elif preset == "soiling_drift":
        rated_kw = (
            inverter_ac_rated_kw
            if inverter_ac_rated_kw is not None
            else round(p0_kwp * 0.95, 2)
        )
        day_pos = {idx: pos for pos, idx in enumerate(daytime_indices)}
        measured_ac_kw = []
        for idx, p in enumerate(expected_ac_kw):
            if idx in day_pos:
                # Monotonic gradual drift: 0% loss at start -> 13% loss at end (clearly soiling, <20% outage)
                frac = day_pos[idx] / max(1, n_day - 1)
                soiling_factor = 1.0 - 0.13 * frac
                measured_ac_kw.append(round(p * soiling_factor, 3))
            else:
                measured_ac_kw.append(round(p, 3))
    elif preset == "string_outage":
        rated_kw = (
            inverter_ac_rated_kw
            if inverter_ac_rated_kw is not None
            else round(p0_kwp * 0.95, 2)
        )
        cutoff = n_steps // 2
        measured_ac_kw = [
            round(p * (0.66 if idx >= cutoff else 1.0), 3)
            for idx, p in enumerate(expected_ac_kw)
        ]
    else:
        # healthy_clear_sky
        rated_kw = (
            inverter_ac_rated_kw
            if inverter_ac_rated_kw is not None
            else round(p0_kwp * 0.95, 2)
        )
        measured_ac_kw = [round(p, 3) for p in expected_ac_kw]

    return {
        "poa_irradiance_w_m2": poa,
        "ambient_temp_c": t_amb,
        "wind_speed_m_s": wind,
        "measured_ac_power_kw": measured_ac_kw,
        "inverter_ac_rated_kw": rated_kw,
    }


# ---------------------------------------------------------------------------
# Strict DB Environment ownership loader
# ---------------------------------------------------------------------------


async def _load_owned_environment_bundle(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
) -> tuple[Environment, list[Building], list[Asset], list[LEC]]:
    """Fetch Environment + related Buildings, Assets, and LECs, enforcing ownership."""
    env_result = await db.execute(
        select(Environment).where(
            Environment.id == environment_id,
            Environment.user_id == user_id,
        )
    )
    env = env_result.scalar_one_or_none()
    if env is None:
        raise AssetDiagnosticsError(404, "Environment not found")

    buildings_result = await db.execute(
        select(Building)
        .where(Building.environment_id == environment_id)
        .order_by(Building.id.asc())
    )
    assets_result = await db.execute(
        select(Asset)
        .where(Asset.environment_id == environment_id)
        .order_by(Asset.id.asc())
    )
    lecs_result = await db.execute(
        select(LEC).where(LEC.environment_id == environment_id).order_by(LEC.id.asc())
    )

    return (
        env,
        list(buildings_result.scalars().all()),
        list(assets_result.scalars().all()),
        list(lecs_result.scalars().all()),
    )


def _extract_finite_float(value: Any) -> float | None:
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    ):
        return float(value)
    return None


# ---------------------------------------------------------------------------
# Public async service entry points
# ---------------------------------------------------------------------------


async def run_second_life_bess_racks(
    db: AsyncSession,
    request: SecondLifeRacksRequest,
    *,
    user_id: int,
) -> SecondLifeRacksResponse:
    """Run integrated second-life BESS rack synthesis, DP arbitrage, KKT sharing & economics."""
    env_hydration: EnvironmentHydrationInfo | None = None
    hydrated_bess_kwh: float | None = None

    if request.environment_id is not None:
        env, _buildings, assets, _lecs = await _load_owned_environment_bundle(
            db, environment_id=request.environment_id, user_id=user_id
        )
        hydrated_fields: list[str] = []
        battery_assets = [a for a in assets if a.asset_type == AssetType.BATTERY]
        if battery_assets:
            total_kwh = math.fsum(
                a.storage_kwh
                if (a.storage_kwh is not None and a.storage_kwh > 0.0)
                else a.capacity_kw * 2.0
                for a in battery_assets
                if a.capacity_kw > 0.0
                or (a.storage_kwh is not None and a.storage_kwh > 0.0)
            )
            if total_kwh > 0.0:
                hydrated_bess_kwh = total_kwh
                hydrated_fields.append("battery_storage_kwh")
        env_hydration = EnvironmentHydrationInfo(
            environment_id=env.id,
            environment_name=env.name,
            country=env.country.value,
            hydrated_fields=hydrated_fields,
        )

    using_preset = request.modules is None
    preset_used: SecondLifePreset | None = (
        (request.preset or "bengtsfors_3500kwh") if using_preset else request.preset
    )
    is_sample_data = using_preset or request.prices_eur_per_mwh is None

    if request.modules is not None:
        modules_payload = [m.model_dump(exclude_none=True) for m in request.modules]
        modules_per_string = request.modules_per_string
        default_prices = _build_diurnal_prices(24, low=28.0, peak=155.0)
    else:
        assert preset_used is not None
        preset_modules, preset_mps, default_prices = _build_second_life_preset(
            preset_used
        )
        modules_per_string = (
            request.modules_per_string
            if "modules_per_string" in request.model_fields_set
            else preset_mps
        )
        modules_payload = [dict(m) for m in preset_modules]
        if hydrated_bess_kwh is not None:
            qual_usable = math.fsum(
                m["nominal_capacity_kwh"] * m["soh"]
                for m in modules_payload
                if m["soh"] > request.min_soh_threshold
            )
            if qual_usable > 0.0:
                scale = hydrated_bess_kwh / qual_usable
                for m in modules_payload:
                    m["nominal_capacity_kwh"] = round(
                        max(1.0, m["nominal_capacity_kwh"] * scale), 3
                    )

    prices = (
        list(request.prices_eur_per_mwh)
        if request.prices_eur_per_mwh is not None
        else default_prices
    )

    binning_params: dict[str, Any] = {
        "modules": modules_payload,
        "modules_per_string": modules_per_string,
        "min_soh_threshold": request.min_soh_threshold,
        "reference_crate": request.reference_crate,
    }
    if request.max_resistance_ohm is not None:
        binning_params["max_resistance_ohm"] = request.max_resistance_ohm

    dispatch_params: dict[str, Any] = {
        "buy_prices_eur_per_kwh": [p / 1000.0 for p in prices],
        "dt_hours": request.dt_hours,
        "soc_min": request.soc_min,
        "soc_max": request.soc_max,
        "charge_efficiency": request.charge_efficiency,
        "discharge_efficiency": request.discharge_efficiency,
    }
    if request.initial_soc is not None:
        dispatch_params["initial_soc"] = request.initial_soc

    economics_overrides: dict[str, Any] = {}
    if request.capex_eur_per_kwh is not None:
        economics_overrides["acquisition_cost_eur_per_kwh"] = (
            request.capex_eur_per_kwh * (70.0 / 150.0)
        )
        economics_overrides["repurposing_bos_cost_eur_per_kwh"] = (
            request.capex_eur_per_kwh * (80.0 / 150.0)
        )
    if request.discount_rate is not None:
        economics_overrides["discount_rate"] = request.discount_rate
    if request.eol_soh_threshold is not None:
        economics_overrides["eol_soh_threshold"] = request.eol_soh_threshold

    calc_input: dict[str, Any] = {
        "binning": binning_params,
        "dispatch": dispatch_params,
    }
    if economics_overrides:
        calc_input["economics"] = economics_overrides

    try:
        raw = analyze_second_life_bess_racks(calc_input)
    except ValueError as exc:
        raise AssetDiagnosticsError(422, str(exc)) from exc

    return SecondLifeRacksResponse(
        preset_used=preset_used,
        is_sample_data=is_sample_data,
        environment_hydration=env_hydration,
        binning=raw["binning"],
        dispatch=raw["dispatch"],
        rack_sharing=raw["rack_sharing"],
        economics=raw["economics"],
        summary=raw["summary"],
    )


async def run_bess_thermal_diagnostics(
    db: AsyncSession,
    request: BessThermalRequest,
    *,
    user_id: int,
) -> BessThermalResponse:
    """Run coupled 2-node electro-thermal BESS TMS baseline vs pre-cooling and Pareto sweep."""
    env_hydration: EnvironmentHydrationInfo | None = None
    hydrated_kwh: float | None = None
    hydrated_kw: float | None = None

    if request.environment_id is not None:
        env, _buildings, assets, _lecs = await _load_owned_environment_bundle(
            db, environment_id=request.environment_id, user_id=user_id
        )
        hydrated_fields: list[str] = []
        battery_assets = [a for a in assets if a.asset_type == AssetType.BATTERY]
        if battery_assets:
            total_kwh = math.fsum(
                a.storage_kwh
                for a in battery_assets
                if a.storage_kwh is not None and a.storage_kwh > 0.0
            )
            total_kw = math.fsum(
                a.capacity_kw for a in battery_assets if a.capacity_kw > 0.0
            )
            if total_kwh > 0.0 and request.energy_capacity_kwh is None:
                hydrated_kwh = total_kwh
                hydrated_fields.append("energy_capacity_kwh")
            if total_kw > 0.0:
                hydrated_kw = total_kw
                if request.p_charge_max_kw is None:
                    hydrated_fields.append("p_charge_max_kw")
                if request.p_discharge_max_kw is None:
                    hydrated_fields.append("p_discharge_max_kw")
        env_hydration = EnvironmentHydrationInfo(
            environment_id=env.id,
            environment_name=env.name,
            country=env.country.value,
            hydrated_fields=hydrated_fields,
        )

    using_preset = request.prices_eur_per_mwh is None or request.t_ambient_c is None
    preset_used: BessThermalPreset | None = (
        (request.preset or "summer_peak_lfp") if using_preset else request.preset
    )
    preset_data = _build_bess_thermal_preset(preset_used or "summer_peak_lfp")

    prices = (
        list(request.prices_eur_per_mwh)
        if request.prices_eur_per_mwh is not None
        else list(preset_data["prices_eur_per_mwh"])
    )
    n_steps = len(prices)

    if request.t_ambient_c is None:
        t_ambient_list = list(preset_data["t_ambient_c"][:n_steps])
        if len(t_ambient_list) < n_steps:
            t_ambient_list.extend(
                [t_ambient_list[-1]] * (n_steps - len(t_ambient_list))
            )
    elif isinstance(request.t_ambient_c, list):
        t_ambient_list = list(request.t_ambient_c)
    else:
        t_ambient_list = [float(request.t_ambient_c)] * n_steps

    energy_kwh = (
        request.energy_capacity_kwh
        if request.energy_capacity_kwh is not None
        else (
            hydrated_kwh
            if hydrated_kwh is not None
            else float(preset_data["energy_capacity_kwh"])
        )
    )

    if request.bess_power_kw is not None:
        bess_power: float | list[float] = request.bess_power_kw
    else:
        scale = energy_kwh / float(preset_data["energy_capacity_kwh"])
        raw_power = preset_data["bess_power_kw"][:n_steps]
        if len(raw_power) < n_steps:
            raw_power = list(raw_power) + [0.0] * (n_steps - len(raw_power))
        bess_power = [round(p * scale, 2) for p in raw_power]

    if request.solar_irradiance_w_m2 is not None:
        solar_irr: float | list[float] = request.solar_irradiance_w_m2
    else:
        raw_solar = preset_data["solar_irradiance_w_m2"][:n_steps]
        if len(raw_solar) < n_steps:
            raw_solar = list(raw_solar) + [0.0] * (n_steps - len(raw_solar))
        solar_irr = list(raw_solar)

    sim_params: dict[str, Any] = {
        "prices_eur_per_mwh": prices,
        "t_ambient_c": t_ambient_list,
        "bess_power_kw": bess_power,
        "solar_irradiance_w_m2": solar_irr,
        "dt_hours": request.dt_hours,
        "energy_capacity_kwh": energy_kwh,
        "chemistry": request.chemistry,
        "tms_architecture": request.tms_architecture,
        "heating_mode": request.heating_mode,
        "baseline_cool_setpoint_c": request.baseline_cool_setpoint_c,
        "baseline_heat_setpoint_c": request.baseline_heat_setpoint_c,
        "t_min_c": request.t_min_c,
        "t_max_c": request.t_max_c,
        "include_timeseries": request.include_timeseries,
    }
    if request.soc_series is not None:
        sim_params["soc_series"] = request.soc_series
    if request.p_charge_max_kw is not None:
        sim_params["p_charge_max_kw"] = request.p_charge_max_kw
    elif hydrated_kw is not None:
        sim_params["p_charge_max_kw"] = hydrated_kw
    if request.p_discharge_max_kw is not None:
        sim_params["p_discharge_max_kw"] = request.p_discharge_max_kw
    elif hydrated_kw is not None:
        sim_params["p_discharge_max_kw"] = hydrated_kw

    try:
        sim_result = simulate_bess_thermal_management(sim_params)
        tradeoff_result: dict[str, Any] | None = None
        if request.include_setpoint_tradeoff:
            tradeoff_params = dict(sim_params)
            tradeoff_params["candidate_cool_setpoints_c"] = list(
                request.candidate_cool_setpoints_c
            )
            tradeoff_result = evaluate_setpoint_tradeoff(tradeoff_params)
    except ValueError as exc:
        raise AssetDiagnosticsError(422, str(exc)) from exc

    return BessThermalResponse(
        preset_used=preset_used,
        is_sample_data=using_preset,
        environment_hydration=env_hydration,
        inputs_summary=sim_result["inputs_summary"],
        baseline=sim_result["baseline"],
        optimized=sim_result["optimized"],
        comparison=sim_result["comparison"],
        setpoint_tradeoff=tradeoff_result,
        prices_eur_per_mwh=prices,
        t_ambient_c=t_ambient_list,
    )


async def run_pv_iec61724_diagnostics(
    db: AsyncSession,
    request: PvIec61724Request,
    *,
    user_id: int,
) -> PvIec61724Response:
    """Run Faiman thermal model, IEC 61724-1 PR, inverter clipping & fault diagnostics."""
    env_hydration: EnvironmentHydrationInfo | None = None
    hydrated_p0_kwp: float | None = None

    if request.environment_id is not None:
        env, _buildings, assets, _lecs = await _load_owned_environment_bundle(
            db, environment_id=request.environment_id, user_id=user_id
        )
        hydrated_fields: list[str] = []
        pv_assets = [a for a in assets if a.asset_type == AssetType.SOLAR_PV]
        total_pv_kw = math.fsum(a.capacity_kw for a in pv_assets if a.capacity_kw > 0.0)
        if total_pv_kw > 0.0 and request.p0_kwp is None:
            hydrated_p0_kwp = total_pv_kw
            hydrated_fields.append("p0_kwp")
        env_hydration = EnvironmentHydrationInfo(
            environment_id=env.id,
            environment_name=env.name,
            country=env.country.value,
            hydrated_fields=hydrated_fields,
        )

    using_preset = request.poa_irradiance_w_m2 is None
    preset_used: PvDiagnosticPreset | None = (
        (request.preset or "healthy_clear_sky") if using_preset else request.preset
    )
    p0_kwp = (
        request.p0_kwp
        if request.p0_kwp is not None
        else (hydrated_p0_kwp if hydrated_p0_kwp is not None else 250.0)
    )

    payload: dict[str, Any] = {
        "p0_kwp": p0_kwp,
        "dt_hours": request.dt_hours,
        "inverter_efficiency": request.inverter_efficiency,
        "nominal_pr": request.nominal_pr,
        "u0": request.u0,
        "u1": request.u1,
        "gamma_per_c": request.gamma_per_c,
    }

    if using_preset:
        assert preset_used is not None
        preset_series = _build_pv_preset(
            preset_used,
            p0_kwp=p0_kwp,
            nominal_pr=request.nominal_pr,
            u0=request.u0,
            u1=request.u1,
            gamma_per_c=request.gamma_per_c,
            inverter_ac_rated_kw=request.inverter_ac_rated_kw,
        )
        poa = preset_series["poa_irradiance_w_m2"]
        measured_ac_kw = preset_series["measured_ac_power_kw"]
        inverter_rated = preset_series["inverter_ac_rated_kw"]
        payload["poa_irradiance_w_m2"] = poa
        payload["ambient_temp_c"] = preset_series["ambient_temp_c"]
        payload["wind_speed_m_s"] = preset_series["wind_speed_m_s"]
        payload["measured_ac_power_kw"] = measured_ac_kw
        if inverter_rated is not None:
            payload["inverter_ac_rated_kw"] = inverter_rated
    else:
        assert request.poa_irradiance_w_m2 is not None
        poa = list(request.poa_irradiance_w_m2)
        n_steps = len(poa)
        payload["poa_irradiance_w_m2"] = poa
        payload["ambient_temp_c"] = (
            list(request.ambient_temp_c)
            if request.ambient_temp_c is not None
            else [20.0] * n_steps
        )
        if request.wind_speed_m_s is not None:
            payload["wind_speed_m_s"] = list(request.wind_speed_m_s)
        if request.ac_energy_kwh is not None:
            payload["ac_energy_kwh"] = list(request.ac_energy_kwh)
            measured_ac_kw = [e / request.dt_hours for e in request.ac_energy_kwh]
        elif request.ac_power_kw is not None:
            payload["ac_power_kw"] = list(request.ac_power_kw)
            measured_ac_kw = list(request.ac_power_kw)
        else:
            assert request.measured_ac_power_kw is not None
            payload["measured_ac_power_kw"] = list(request.measured_ac_power_kw)
            measured_ac_kw = list(request.measured_ac_power_kw)

        if request.dc_energy_kwh is not None:
            payload["dc_energy_kwh"] = list(request.dc_energy_kwh)
        if request.dc_power_kw is not None:
            payload["dc_power_kw"] = list(request.dc_power_kw)
        inverter_rated = request.inverter_ac_rated_kw
        if inverter_rated is not None:
            payload["inverter_ac_rated_kw"] = inverter_rated

    try:
        raw = evaluate_pv_performance(payload)
    except ValueError as exc:
        raise AssetDiagnosticsError(422, str(exc)) from exc

    return PvIec61724Response(
        preset_used=preset_used,
        is_sample_data=using_preset,
        environment_hydration=env_hydration,
        p0_kwp=p0_kwp,
        inverter_ac_rated_kw=inverter_rated,
        poa_irradiance_w_m2=poa,
        measured_ac_power_kw=measured_ac_kw,
        faiman=raw["faiman"],
        iec61724=raw["iec61724"],
        clipping=raw["clipping"],
        diagnostics=raw["diagnostics"],
        reconciliation=raw["reconciliation"],
    )


async def validate_environment_site(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
) -> SiteValidationResponse:
    """Hydrate a real DB Environment and run deterministic pre-simulation site validation."""
    env, buildings, assets, lecs = await _load_owned_environment_bundle(
        db, environment_id=environment_id, user_id=user_id
    )

    env_meta = env.metadata_ if isinstance(env.metadata_, dict) else {}
    grid_export_limit_kw = _extract_finite_float(env_meta.get("grid_export_limit_kw"))
    if grid_export_limit_kw is None and lecs:
        lec_capacity = math.fsum(
            lec.transformer_capacity_kw
            for lec in lecs
            if lec.transformer_capacity_kw is not None
            and lec.transformer_capacity_kw > 0.0
        )
        if lec_capacity > 0.0:
            grid_export_limit_kw = lec_capacity

    site_assets: list[dict[str, Any]] = []

    for lec in lecs:
        if (
            lec.transformer_capacity_kw is not None
            and lec.transformer_capacity_kw > 0.0
        ):
            site_assets.append(
                {
                    "id": f"lec-grid-{lec.id}",
                    "asset_type": "GRID",
                    "capacity_kw": float(lec.transformer_capacity_kw),
                }
            )

    for bldg in buildings:
        site_assets.append(
            {
                "id": f"building-{bldg.id}-elec",
                "asset_type": "ELECTRICITY_DEMAND",
            }
        )
        if (
            bldg.heating_demand_kwh_m2_yr is not None
            and bldg.heating_demand_kwh_m2_yr > 0.0
        ):
            site_assets.append(
                {
                    "id": f"building-{bldg.id}-heat",
                    "asset_type": "HEAT_DEMAND",
                }
            )

    for asset in assets:
        meta = asset.metadata_ if isinstance(asset.metadata_, dict) else {}
        asset_type = asset.asset_type.value
        flat: dict[str, Any] = {
            "id": f"asset-{asset.id}",
            "asset_type": asset_type,
            "capacity_kw": asset.capacity_kw,
        }
        if asset.storage_kwh is not None or asset_type == "BATTERY":
            flat["storage_kwh"] = asset.storage_kwh

        if asset_type == "HEAT_PUMP":
            cop_val = meta.get("cop", asset.efficiency)
            if cop_val is not None:
                flat["cop"] = cop_val
        elif asset_type == "CHP":
            if asset.efficiency is not None:
                flat["efficiency"] = asset.efficiency
            if "electric_efficiency" in meta:
                flat["electric_efficiency"] = meta["electric_efficiency"]
            if "thermal_efficiency" in meta:
                flat["thermal_efficiency"] = meta["thermal_efficiency"]
        elif asset.efficiency is not None:
            flat["efficiency"] = asset.efficiency

        for soc_key in ("min_soc", "max_soc", "initial_soc"):
            if soc_key in meta:
                flat[soc_key] = meta[soc_key]
        if "curtailment_allowed" in meta:
            flat["curtailment_allowed"] = meta["curtailment_allowed"]

        site_assets.append(flat)

    connections: list[dict[str, Any]] = []
    raw_connections = env_meta.get("site_connections")
    if isinstance(raw_connections, list):
        for entry in raw_connections:
            if isinstance(entry, dict) and {
                "source_id",
                "target_id",
                "carrier",
            }.issubset(entry.keys()):
                connections.append(entry)

    site_payload: dict[str, Any] = {
        "id": f"environment-{env.id}",
        "grid_export_limit_kw": grid_export_limit_kw,
        "assets": site_assets,
        "connections": connections,
    }
    validation = validate_site_model(site_payload)
    issues = [SiteValidationIssue(**issue) for issue in validation["issues"]]
    error_count = sum(1 for item in issues if item.severity == "error")
    warning_count = sum(1 for item in issues if item.severity == "warning")

    return SiteValidationResponse(
        environment_id=env.id,
        environment_name=env.name,
        country=env.country.value,
        valid=bool(validation["valid"]),
        error_count=error_count,
        warning_count=warning_count,
        asset_count=len(assets),
        building_count=len(buildings),
        grid_export_limit_kw=grid_export_limit_kw,
        issues=issues,
    )
