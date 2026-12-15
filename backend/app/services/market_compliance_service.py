"""Service layer for EU NC DR baseline-gaming auditing and 15-min MTU settlement."""

from __future__ import annotations

import math
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType
from app.repositories.asset import get_assets
from app.repositories.environment import get_environment
from app.repositories.lec import get_lecs_by_environment
from app.schemas.market_compliance import (
    ComplianceDataSource,
    EnvironmentComplianceContext,
    Mtu15MinImpactRequest,
    Mtu15MinImpactResponse,
    MtuPresetId,
    NcDrAuditRequest,
    NcDrAuditResponse,
    NcDrPresetId,
)
from app.services.calculations.nc_dr_baseline_audit import (
    audit_baseline_gaming_risk,
    benchmark_nc_dr_cbl_methods,
    evaluate_mtu_15min_settlement_alignment,
)

# Deterministic diurnal base shape (24 hourly multipliers for commercial load)
_DIURNAL_COMMERCIAL_24H: tuple[float, ...] = (
    0.52,
    0.49,
    0.48,
    0.48,
    0.50,
    0.56,
    0.68,
    0.84,
    0.96,
    1.02,
    1.05,
    1.04,
    1.01,
    1.02,
    1.04,
    1.06,
    1.08,
    1.10,
    1.05,
    0.96,
    0.82,
    0.70,
    0.62,
    0.56,
)

_COUNTRY_DEFAULT_PRICES: dict[str, tuple[float, float, float]] = {
    # country: (dr_activation_eur_per_mwh, brp_imbalance_eur_per_mwh, capacity_tariff_eur_per_kw)
    "NL": (195.0, 135.0, 2.8),
    "SE": (145.0, 95.0, 3.1),
    "BE": (210.0, 140.0, 4.2),
}


def _country_code(raw: Any) -> str:
    """Normalize a country enum or string into an uppercase 2-letter code."""
    if hasattr(raw, "value"):
        return str(raw.value).upper()
    return str(raw).upper()


def _build_nc_dr_preset(
    preset_id: NcDrPresetId,
    *,
    scale_factor: float = 1.0,
) -> dict[str, Any]:
    """Build deterministic, physically plausible EU NC DR sample datasets."""
    n_hist_days = 12
    hist_day_temps_base = (
        11.2,
        10.5,
        9.8,
        12.0,
        8.6,
        9.4,
        10.8,
        7.9,
        11.6,
        8.8,
        10.1,
        9.2,
    )
    day_offsets = (
        -0.025,
        0.015,
        -0.010,
        0.020,
        -0.018,
        0.012,
        -0.008,
        0.022,
        -0.014,
        0.009,
        -0.006,
        0.011,
    )
    base_peak_kw = 185.0 * scale_factor
    heating_slope_kw_per_c = 5.2 * scale_factor
    heating_base_c = 18.0
    cooling_base_c = 22.0

    historical_days_temp_c: list[list[float]] = []
    historical_days_kw: list[list[float]] = []

    for d in range(n_hist_days):
        base_t = hist_day_temps_base[d]
        day_temps: list[float] = []
        day_loads: list[float] = []
        for h in range(24):
            # Mild diurnal temperature swing around base_t
            temp_h = base_t + 2.2 * math.sin((h - 9) * math.pi / 12.0)
            hdh = max(0.0, heating_base_c - temp_h)
            noise = 1.0 + day_offsets[d] * (0.7 + 0.3 * math.cos(h * 0.5))
            load_h = (
                base_peak_kw * _DIURNAL_COMMERCIAL_24H[h] * noise
                + heating_slope_kw_per_c * hdh
            )
            day_temps.append(round(temp_h, 2))
            day_loads.append(round(max(10.0, load_h), 3))
        historical_days_temp_c.append(day_temps)
        historical_days_kw.append(day_loads)

    if preset_id == "clean_weather_shift_nl":
        # Genuine cold snap in NL: ~6.0 C colder during afternoon, dropping an extra 3.5 C at dusk
        hist_mean_temp = math.fsum(hist_day_temps_base) / n_hist_days
        evt_base_temp = 4.0
        temp_drop_c = hist_mean_temp - evt_base_temp
        expected_shift_kw = round(heating_slope_kw_per_c * temp_drop_c, 2)

        event_day_temp_c: list[float] = []
        counterfactual: list[float] = []
        metered: list[float] = []
        event_window = [16, 17, 18, 19]
        pre_window = [13, 14, 15]
        post_window = [20, 21]

        for h in range(24):
            dusk_drop = 3.5 if h >= 16 else 0.0
            temp_h = (
                evt_base_temp - dusk_drop + 2.2 * math.sin((h - 9) * math.pi / 12.0)
            )
            hdh = max(0.0, heating_base_c - temp_h)
            true_kw = (
                base_peak_kw * _DIURNAL_COMMERCIAL_24H[h] + heating_slope_kw_per_c * hdh
            )
            if h in event_window:
                actual_kw = max(25.0, true_kw - 68.0 * scale_factor)
            elif h in post_window:
                actual_kw = true_kw + 9.0 * scale_factor
            else:
                actual_kw = true_kw
            event_day_temp_c.append(round(temp_h, 2))
            counterfactual.append(round(true_kw, 3))
            metered.append(round(actual_kw, 3))

        return {
            "scenario_id": preset_id,
            "scenario_label": "Clean Cold-Snap Weather Shift (NL — Sample)",
            "scenario_description": (
                "Legitimate Dutch winter cold snap (-6 °C afternoon, deepening -3.5 °C at dusk) "
                "lifting heat-pump demand. Weather Regression CBL tracks evening DMD counterfactual "
                "more accurately than SDA, while the gaming auditor keeps risk at 'low'."
            ),
            "country": "NL",
            "payload": {
                "historical_days_kw": historical_days_kw,
                "event_day_metered_kw": metered,
                "counterfactual_true_load_kw": counterfactual,
                "event_window_indices": event_window,
                "pre_event_window_indices": pre_window,
                "post_event_window_indices": post_window,
                "historical_days_temp_c": historical_days_temp_c,
                "event_day_temp_c": event_day_temp_c,
                "heating_base_temp_c": heating_base_c,
                "cooling_base_temp_c": cooling_base_c,
                "dt_hours": 1.0,
                "dr_activation_price_eur_per_mwh": 195.0,
                "brp_imbalance_price_eur_per_mwh": 135.0,
                "sda_cap_fraction": 0.20,
                "expected_weather_shift_kw": expected_shift_kw,
            },
        }

    if preset_id == "pre_event_sandbagging_30pct":
        # Normal weather day, deliberate +30% pre-event load inflation during hours 13-15
        evt_base_temp = 9.9
        event_day_temp_c = []
        counterfactual = []
        metered = []
        event_window = [16, 17, 18, 19]
        pre_window = [13, 14, 15]
        post_window = [20, 21]

        for h in range(24):
            temp_h = evt_base_temp + 2.2 * math.sin((h - 9) * math.pi / 12.0)
            hdh = max(0.0, heating_base_c - temp_h)
            true_kw = (
                base_peak_kw * _DIURNAL_COMMERCIAL_24H[h] + heating_slope_kw_per_c * hdh
            )
            if h in pre_window:
                # Deliberate +30% pre-event baseline inflation (sandbagging)
                actual_kw = true_kw * 1.30
            elif h in event_window:
                # Modest genuine curtailment while SDA inflates CBL by +20% cap
                actual_kw = max(25.0, true_kw - 42.0 * scale_factor)
            elif h in post_window:
                actual_kw = true_kw + 14.0 * scale_factor
            else:
                actual_kw = true_kw
            event_day_temp_c.append(round(temp_h, 2))
            counterfactual.append(round(true_kw, 3))
            metered.append(round(actual_kw, 3))

        return {
            "scenario_id": preset_id,
            "scenario_label": "Pre-Event +30% Sandbagging Inflation (Sample)",
            "scenario_description": (
                "Adversarial +30% unexplained pre-event load inflation during hours 13–15 "
                "on a mild-weather day. Triggers the +20% Same-Day Adjustment cap, inflates "
                "claimed curtailment well above DMD truth, and flags 'high' gaming risk."
            ),
            "country": "NL",
            "payload": {
                "historical_days_kw": historical_days_kw,
                "event_day_metered_kw": metered,
                "counterfactual_true_load_kw": counterfactual,
                "event_window_indices": event_window,
                "pre_event_window_indices": pre_window,
                "post_event_window_indices": post_window,
                "historical_days_temp_c": historical_days_temp_c,
                "event_day_temp_c": event_day_temp_c,
                "heating_base_temp_c": heating_base_c,
                "cooling_base_temp_c": cooling_base_c,
                "dt_hours": 1.0,
                "dr_activation_price_eur_per_mwh": 195.0,
                "brp_imbalance_price_eur_per_mwh": 135.0,
                "sda_cap_fraction": 0.20,
                "expected_weather_shift_kw": 0.0,
            },
        }

    # high_rebound_ev_depot_se — Moderate pre-conditioning + strong post-event EV snapback
    evt_base_temp = 9.8
    event_day_temp_c = []
    counterfactual = []
    metered = []
    event_window = [17, 18, 19]
    pre_window = [14, 15, 16]
    post_window = [20, 21]

    for h in range(24):
        temp_h = evt_base_temp + 2.2 * math.sin((h - 9) * math.pi / 12.0)
        hdh = max(0.0, heating_base_c - temp_h)
        true_kw = (
            base_peak_kw * _DIURNAL_COMMERCIAL_24H[h] + heating_slope_kw_per_c * hdh
        )
        if h in pre_window:
            # Mild +8% EV depot pre-charging before DR event
            actual_kw = true_kw * 1.08
        elif h in event_window:
            actual_kw = max(25.0, true_kw - 78.0 * scale_factor)
        elif h in post_window:
            # Heavy post-event EV catch-up rebound (~55% of curtailed energy)
            actual_kw = true_kw + 74.0 * scale_factor
        else:
            actual_kw = true_kw
        event_day_temp_c.append(round(temp_h, 2))
        counterfactual.append(round(true_kw, 3))
        metered.append(round(actual_kw, 3))

    return {
        "scenario_id": preset_id,
        "scenario_label": "High-Rebound EV Depot Snapback (SE — Sample)",
        "scenario_description": (
            "SE3 commercial EV depot with +8% pre-event pre-conditioning and heavy "
            "post-event catch-up charging (>50% rebound ratio). Triggers 'moderate' risk "
            "and post-event rebound monitoring guidance."
        ),
        "country": "SE",
        "payload": {
            "historical_days_kw": historical_days_kw,
            "event_day_metered_kw": metered,
            "counterfactual_true_load_kw": counterfactual,
            "event_window_indices": event_window,
            "pre_event_window_indices": pre_window,
            "post_event_window_indices": post_window,
            "historical_days_temp_c": historical_days_temp_c,
            "event_day_temp_c": event_day_temp_c,
            "heating_base_temp_c": heating_base_c,
            "cooling_base_temp_c": cooling_base_c,
            "dt_hours": 1.0,
            "dr_activation_price_eur_per_mwh": 145.0,
            "brp_imbalance_price_eur_per_mwh": 95.0,
            "sda_cap_fraction": 0.20,
            "expected_weather_shift_kw": 0.0,
        },
    }


def _build_mtu_15min_preset(
    preset_id: MtuPresetId,
    *,
    scale_factor: float = 1.0,
) -> dict[str, Any]:
    """Build deterministic 96-quarter (24h) 15-min MTU settlement presets."""
    n_quarters = 96
    load_15: list[float] = []
    pv_15: list[float] = []
    bess_15: list[float] = []
    price_15: list[float] = []
    imbalance_15: list[float] = []

    if preset_id == "nl_solar_ramp_negative_prices":
        for q in range(n_quarters):
            hour = q // 4
            sub = q % 4
            # Commercial load with intra-hour ramp shape
            base_load = (
                150.0
                * _DIURNAL_COMMERCIAL_24H[hour]
                * (1.0 + 0.08 * math.sin((sub - 1.5) * 0.9))
                * scale_factor
            )
            # Steep quarter-hourly solar PV curve with cloud transients
            t_hr = q / 4.0
            if 6.0 <= t_hr <= 19.5:
                solar_bell = math.sin((t_hr - 6.0) * math.pi / 13.5)
                cloud_ripple = 1.0 + (0.18 if sub in (1, 2) else -0.18) * (
                    1.0 if 8 <= hour <= 16 else 0.3
                )
                pv_kw = max(
                    0.0, 290.0 * (solar_bell**1.35) * cloud_ripple * scale_factor
                )
            else:
                pv_kw = 0.0

            # NL SDAC 15-min spot prices: sharp midday negative dips + evening peak spikes
            if 11 <= hour <= 14:
                quarter_swing = (-30.0, -58.0, -68.0, -24.0)[sub]
                spot = -18.0 + quarter_swing
            elif 17 <= hour <= 20:
                quarter_swing = (-18.0, 32.0, 74.0, 12.0)[sub]
                spot = 158.0 + quarter_swing
            elif 7 <= hour <= 10:
                quarter_swing = (26.0, 8.0, -14.0, -28.0)[sub]
                spot = 88.0 + quarter_swing
            else:
                quarter_swing = (-8.0, 4.0, 10.0, -6.0)[sub]
                spot = 64.0 + quarter_swing

            # 15-min responsive BESS: charges hard in most negative quarters, discharges in peak quarters
            if spot < -20.0:
                bess_kw = -min(135.0 * scale_factor, max(0.0, pv_kw - base_load) * 0.85)
            elif spot > 180.0:
                bess_kw = 115.0 * scale_factor
            elif 17 <= hour <= 20 and sub in (0, 3):
                bess_kw = -20.0 * scale_factor
            else:
                bess_kw = 0.0

            load_15.append(round(base_load, 3))
            pv_15.append(round(pv_kw, 3))
            bess_15.append(round(bess_kw, 3))
            price_15.append(round(spot, 2))
            imbalance_15.append(round(abs(spot) + 38.0, 2))

        return {
            "scenario_id": preset_id,
            "scenario_label": "NL Solar Ramp & Negative 15-Min Prices (Sample)",
            "scenario_description": (
                "24-hour NL commercial PV+BESS profile with steep intra-hour cloud ramps, "
                "midday negative 15-min spot prices down to -86 €/MWh, and evening peak "
                "spikes. Demonstrates intra-hour ramp capture, negative-price avoidance, "
                "and BRP imbalance reduction under 15-min SDAC alignment."
            ),
            "country": "NL",
            "payload": {
                "load_15min_kw": load_15,
                "pv_15min_kw": pv_15,
                "bess_dispatch_15min_kw": bess_15,
                "price_15min_eur_per_mwh": price_15,
                "imbalance_price_15min_eur_per_mwh": imbalance_15,
                "capacity_tariff_eur_per_kw": 2.8,
            },
        }

    if preset_id == "be_capacity_peak_15min":
        for q in range(n_quarters):
            hour = q // 4
            sub = q % 4
            base_load = 165.0 * _DIURNAL_COMMERCIAL_24H[hour] * scale_factor
            # Short 15-min industrial / fleet burst spikes hidden by 60-min averaging
            if hour in (9, 10, 14, 18) and sub == 2:
                base_load += 105.0 * scale_factor
            elif hour in (9, 10, 14, 18) and sub == 0:
                base_load -= 22.0 * scale_factor

            t_hr = q / 4.0
            pv_kw = (
                max(0.0, 120.0 * math.sin((t_hr - 6.5) * math.pi / 12.5) * scale_factor)
                if 6.5 <= t_hr <= 19.0
                else 0.0
            )
            # Partial BESS shaving on the burst quarter
            bess_kw = (
                32.0 * scale_factor
                if (hour in (9, 10, 14, 18) and sub == 2)
                else (
                    -12.0 * scale_factor
                    if (hour in (12, 13) and sub in (1, 2))
                    else 0.0
                )
            )
            spot = (
                138.0 + (-14.0, 6.0, 42.0, -10.0)[sub]
                if 17 <= hour <= 20
                else 78.0 + (-10.0, 4.0, 14.0, -8.0)[sub]
            )
            load_15.append(round(max(10.0, base_load), 3))
            pv_15.append(round(pv_kw, 3))
            bess_15.append(round(bess_kw, 3))
            price_15.append(round(spot, 2))
            imbalance_15.append(round(abs(spot) + 32.0, 2))

        return {
            "scenario_id": preset_id,
            "scenario_label": "BE 15-Min Quarter-Hourly Capacity Peak (Sample)",
            "scenario_description": (
                "Belgian commercial site with 15-minute fleet/process demand bursts "
                "settled under a 4.20 €/kW quarter-hourly capacity tariff. Quantifies "
                "hidden 15-min peak visibility delta versus 60-min hourly metering."
            ),
            "country": "BE",
            "payload": {
                "load_15min_kw": load_15,
                "pv_15min_kw": pv_15,
                "bess_dispatch_15min_kw": bess_15,
                "price_15min_eur_per_mwh": price_15,
                "imbalance_price_15min_eur_per_mwh": imbalance_15,
                "capacity_tariff_eur_per_kw": 4.2,
            },
        }

    # se_bess_intraday_arbitrage — SE3 high intra-hour MARI/PICASSO volatility
    for q in range(n_quarters):
        hour = q // 4
        sub = q % 4
        base_load = 140.0 * _DIURNAL_COMMERCIAL_24H[hour] * scale_factor
        t_hr = q / 4.0
        pv_kw = (
            max(0.0, 140.0 * math.sin((t_hr - 6.0) * math.pi / 13.0) * scale_factor)
            if 6.0 <= t_hr <= 19.0
            else 0.0
        )
        # Pronounced intra-hour MARI/PICASSO balancing spreads inside each peak hour
        if 7 <= hour <= 10 or 16 <= hour <= 21:
            quarter_spread = (-52.0, 48.0, 68.0, -64.0)[sub]
            spot = 112.0 + quarter_spread
            # Fast BESS intra-hour arbitrage (zero hourly average net shift, pure ramp capture!)
            bess_kw = (-95.0, 80.0, 110.0, -95.0)[sub] * scale_factor
        elif 12 <= hour <= 14:
            quarter_spread = (-22.0, -35.0, -18.0, 12.0)[sub]
            spot = 8.0 + quarter_spread
            bess_kw = (-55.0 if spot < 0.0 else 15.0) * scale_factor
        else:
            quarter_spread = (-12.0, 14.0, 10.0, -12.0)[sub]
            spot = 46.0 + quarter_spread
            bess_kw = (-25.0, 25.0, 20.0, -20.0)[sub] * scale_factor

        load_15.append(round(base_load, 3))
        pv_15.append(round(pv_kw, 3))
        bess_15.append(round(bess_kw, 3))
        price_15.append(round(spot, 2))
        imbalance_15.append(round(abs(spot) + 28.0, 2))

    return {
        "scenario_id": preset_id,
        "scenario_label": "SE3 15-Min MARI/PICASSO BESS Arbitrage (Sample)",
        "scenario_description": (
            "Sweden SE3 energy park with strong intra-hour 15-minute balancing price "
            "volatility. Fast BESS ramping captures intra-hour price-volume covariance "
            "that is completely invisible under 60-minute hourly settlement."
        ),
        "country": "SE",
        "payload": {
            "load_15min_kw": load_15,
            "pv_15min_kw": pv_15,
            "bess_dispatch_15min_kw": bess_15,
            "price_15min_eur_per_mwh": price_15,
            "imbalance_price_15min_eur_per_mwh": imbalance_15,
            "capacity_tariff_eur_per_kw": 3.1,
        },
    }


class MarketComplianceService:
    """Orchestrates EU NC DR CBL audits and 15-min MTU settlement analyses."""

    async def _hydrate_environment_context(
        self,
        db: AsyncSession,
        environment_id: int,
        user_id: int,
    ) -> EnvironmentComplianceContext:
        """Load owned DB environment, LEC transformer limit, and PV/BESS summary."""
        env = await get_environment(db, environment_id)
        if env is None or env.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )

        assets = await get_assets(db, environment_id, limit=500, user_id=user_id)
        lecs = await get_lecs_by_environment(db, environment_id)

        pv_kw = math.fsum(
            float(a.capacity_kw) for a in assets if a.asset_type == AssetType.SOLAR_PV
        )
        bess_kw = math.fsum(
            float(a.capacity_kw) for a in assets if a.asset_type == AssetType.BATTERY
        )
        bess_kwh = math.fsum(
            float(a.storage_kwh or 0.0)
            for a in assets
            if a.asset_type == AssetType.BATTERY
        )
        transformer_kw: float | None = None
        if lecs:
            transformer_kw = math.fsum(
                float(lec.transformer_capacity_kw) for lec in lecs
            )

        return EnvironmentComplianceContext(
            environment_id=int(env.id),
            environment_name=str(env.name),
            country=_country_code(env.country),
            transformer_capacity_kw=transformer_kw,
            pv_capacity_kw=round(pv_kw, 3),
            bess_power_kw=round(bess_kw, 3),
            bess_storage_kwh=round(bess_kwh, 3),
            asset_count=len(assets),
        )

    async def run_nc_dr_audit(
        self,
        db: AsyncSession,
        user_id: int,
        request: NcDrAuditRequest,
    ) -> NcDrAuditResponse:
        """Run 5-CBL DMD benchmark and 4-indicator baseline-gaming risk audit."""
        env_ctx: EnvironmentComplianceContext | None = None
        if request.environment_id is not None:
            env_ctx = await self._hydrate_environment_context(
                db, request.environment_id, user_id
            )

        is_custom = request.historical_days_kw is not None
        if is_custom:
            country = env_ctx.country if env_ctx is not None else "NL"
            default_dr, default_imb, _ = _COUNTRY_DEFAULT_PRICES.get(
                country, (180.0, 120.0, 2.8)
            )
            payload: dict[str, Any] = {
                "historical_days_kw": request.historical_days_kw,
                "event_day_metered_kw": request.event_day_metered_kw,
                "counterfactual_true_load_kw": request.counterfactual_true_load_kw,
                "event_window_indices": request.event_window_indices,
                "pre_event_window_indices": request.pre_event_window_indices,
                "post_event_window_indices": request.post_event_window_indices,
                "historical_days_temp_c": request.historical_days_temp_c,
                "event_day_temp_c": request.event_day_temp_c,
                "heating_base_temp_c": request.heating_base_temp_c,
                "cooling_base_temp_c": request.cooling_base_temp_c,
                "dt_hours": request.dt_hours if request.dt_hours is not None else 1.0,
                "dr_activation_price_eur_per_mwh": (
                    request.dr_activation_price_eur_per_mwh
                    if request.dr_activation_price_eur_per_mwh is not None
                    else default_dr
                ),
                "brp_imbalance_price_eur_per_mwh": (
                    request.brp_imbalance_price_eur_per_mwh
                    if request.brp_imbalance_price_eur_per_mwh is not None
                    else default_imb
                ),
                "sda_cap_fraction": (
                    request.sda_cap_fraction
                    if request.sda_cap_fraction is not None
                    else 0.20
                ),
                "dmd_submeter_curtailment_kwh": request.dmd_submeter_curtailment_kwh,
                "expected_weather_shift_kw": (
                    request.expected_weather_shift_kw
                    if request.expected_weather_shift_kw is not None
                    else 0.0
                ),
            }
            scenario_id = "custom_nc_dr_series"
            scenario_label = "Custom NC DR Series"
            scenario_description = (
                "User-supplied historical baseline, metered event-day profile, and "
                "DMD counterfactual benchmarked across five canonical EU NC DR CBLs."
            )
            is_sample_preset = False
            data_source: ComplianceDataSource = (
                "database_environment_with_custom_series"
                if env_ctx is not None
                else "user_supplied"
            )
        else:
            preset_id: NcDrPresetId = request.preset or "clean_weather_shift_nl"
            scale = 1.0
            if env_ctx is not None and env_ctx.transformer_capacity_kw:
                scale = max(0.35, min(5.0, env_ctx.transformer_capacity_kw / 400.0))
            built = _build_nc_dr_preset(preset_id, scale_factor=scale)
            payload = dict(built["payload"])
            country = env_ctx.country if env_ctx is not None else str(built["country"])
            if env_ctx is not None and request.dr_activation_price_eur_per_mwh is None:
                dr_def, imb_def, _ = _COUNTRY_DEFAULT_PRICES.get(
                    country, (180.0, 120.0, 2.8)
                )
                payload["dr_activation_price_eur_per_mwh"] = dr_def
                if request.brp_imbalance_price_eur_per_mwh is None:
                    payload["brp_imbalance_price_eur_per_mwh"] = imb_def

            # Honor explicit scalar parameter overrides on top of sample presets
            if request.dt_hours is not None:
                payload["dt_hours"] = request.dt_hours
            if request.dr_activation_price_eur_per_mwh is not None:
                payload["dr_activation_price_eur_per_mwh"] = (
                    request.dr_activation_price_eur_per_mwh
                )
            if request.brp_imbalance_price_eur_per_mwh is not None:
                payload["brp_imbalance_price_eur_per_mwh"] = (
                    request.brp_imbalance_price_eur_per_mwh
                )
            if request.sda_cap_fraction is not None:
                payload["sda_cap_fraction"] = request.sda_cap_fraction
            if request.dmd_submeter_curtailment_kwh is not None:
                payload["dmd_submeter_curtailment_kwh"] = (
                    request.dmd_submeter_curtailment_kwh
                )
            if request.expected_weather_shift_kw is not None:
                payload["expected_weather_shift_kw"] = request.expected_weather_shift_kw

            scenario_id = str(built["scenario_id"])
            scenario_label = str(built["scenario_label"])
            scenario_description = str(built["scenario_description"])
            is_sample_preset = True
            data_source = (
                "database_environment_with_sample_profile"
                if env_ctx is not None
                else "sample_preset"
            )

        try:
            benchmark_raw = benchmark_nc_dr_cbl_methods(payload)
            gaming_raw = audit_baseline_gaming_risk(payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        return NcDrAuditResponse.model_validate(
            {
                "scenario_id": scenario_id,
                "scenario_label": scenario_label,
                "scenario_description": scenario_description,
                "is_sample_preset": is_sample_preset,
                "data_source": data_source,
                "country": country,
                "environment_context": (
                    env_ctx.model_dump() if env_ctx is not None else None
                ),
                "event_day_metered_kw": list(payload["event_day_metered_kw"]),
                "counterfactual_true_load_kw": list(
                    payload["counterfactual_true_load_kw"]
                ),
                "benchmark": benchmark_raw,
                "gaming_audit": gaming_raw,
            }
        )

    async def run_mtu_15min_impact(
        self,
        db: AsyncSession,
        user_id: int,
        request: Mtu15MinImpactRequest,
    ) -> Mtu15MinImpactResponse:
        """Evaluate 60-min hourly baseline vs 15-min MTU settlement alignment."""
        env_ctx: EnvironmentComplianceContext | None = None
        if request.environment_id is not None:
            env_ctx = await self._hydrate_environment_context(
                db, request.environment_id, user_id
            )

        is_custom = request.load_15min_kw is not None
        if is_custom:
            country = env_ctx.country if env_ctx is not None else "NL"
            _, _, default_cap = _COUNTRY_DEFAULT_PRICES.get(
                country, (180.0, 120.0, 2.8)
            )
            payload: dict[str, Any] = {
                "load_15min_kw": request.load_15min_kw,
                "pv_15min_kw": request.pv_15min_kw,
                "bess_dispatch_15min_kw": request.bess_dispatch_15min_kw,
                "price_15min_eur_per_mwh": request.price_15min_eur_per_mwh,
                "imbalance_price_15min_eur_per_mwh": request.imbalance_price_15min_eur_per_mwh,
                "committed_schedule_60min_kw": request.committed_schedule_60min_kw,
                "capacity_tariff_eur_per_kw": (
                    request.capacity_tariff_eur_per_kw
                    if request.capacity_tariff_eur_per_kw is not None
                    else default_cap
                ),
            }
            scenario_id = "custom_mtu_15min_series"
            scenario_label = "Custom 15-Min MTU Profile"
            scenario_description = (
                "User-supplied quarter-hourly load, PV, BESS, and spot price profile "
                "evaluating 60-min hourly baseline vs 15-min MTU settlement alignment."
            )
            is_sample_preset = False
            data_source: ComplianceDataSource = (
                "database_environment_with_custom_series"
                if env_ctx is not None
                else "user_supplied"
            )
        else:
            preset_id: MtuPresetId = request.preset or "nl_solar_ramp_negative_prices"
            scale = 1.0
            if env_ctx is not None and env_ctx.transformer_capacity_kw:
                scale = max(0.35, min(5.0, env_ctx.transformer_capacity_kw / 400.0))
            built = _build_mtu_15min_preset(preset_id, scale_factor=scale)
            payload = dict(built["payload"])
            country = env_ctx.country if env_ctx is not None else str(built["country"])
            if env_ctx is not None and request.capacity_tariff_eur_per_kw is None:
                _, _, cap_def = _COUNTRY_DEFAULT_PRICES.get(
                    country, (180.0, 120.0, 2.8)
                )
                payload["capacity_tariff_eur_per_kw"] = cap_def
            if request.capacity_tariff_eur_per_kw is not None:
                payload["capacity_tariff_eur_per_kw"] = (
                    request.capacity_tariff_eur_per_kw
                )

            scenario_id = str(built["scenario_id"])
            scenario_label = str(built["scenario_label"])
            scenario_description = str(built["scenario_description"])
            is_sample_preset = True
            data_source = (
                "database_environment_with_sample_profile"
                if env_ctx is not None
                else "sample_preset"
            )

        try:
            result = evaluate_mtu_15min_settlement_alignment(payload)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        return Mtu15MinImpactResponse.model_validate(
            {
                "scenario_id": scenario_id,
                "scenario_label": scenario_label,
                "scenario_description": scenario_description,
                "is_sample_preset": is_sample_preset,
                "data_source": data_source,
                "country": country,
                "environment_context": (
                    env_ctx.model_dump() if env_ctx is not None else None
                ),
                **result,
            }
        )


def get_market_compliance_service() -> MarketComplianceService:
    """FastAPI dependency provider for ``MarketComplianceService``."""
    return MarketComplianceService()
