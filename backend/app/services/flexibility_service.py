"""Application service for P6 Conservative Flexibility Region & P7 Market Flex Offers.

Bridges real database ``Environment``, ``Building``, and ``Asset`` records to
the pure calculation engines in ``app.services.calculations.flexibility_envelope``
(KER4.2 conservative inner/stochastic DER envelopes) and
``app.services.calculations.flexibility_market`` (ADR 0001 grid-centric
Flexibility Region aggregation and NL/SE/BE 15-min MTU market eligibility).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType, Country
from app.models.environment import Environment
from app.repositories import asset as asset_repo
from app.repositories import building as building_repo
from app.repositories import environment as environment_repo
from app.repositories import workspace_repository
from app.schemas.flexibility import (
    AssetFlexibilityContribution,
    FlexibilityRegionRequest,
    FlexibilityRegionResponse,
    FlexibilityRegionSummary,
    FlexOfferItem,
    MarketOfferGenerationRequest,
    MarketOffersResponse,
    MarketProductRuleItem,
    MarketProductsResponse,
    RecommendedStackItem,
)
from app.services.calculations.flexibility_envelope import (
    aggregate_flexibility_regions,
    probit,
)
from app.services.calculations.flexibility_market import (
    compute_flexibility_region,
    evaluate_market_eligibility,
    get_market_rules,
)

# ---------------------------------------------------------------------------
# Product metadata, aliases, and indicative country market pricing
# ---------------------------------------------------------------------------

_SERVICE_ORDER: tuple[str, ...] = (
    "DAY_AHEAD",
    "INTRADAY",
    "FCR",
    "aFRR",
    "mFRR",
    "CONGESTION_MANAGEMENT",
)

_PRODUCT_CODE_ALIASES: dict[str, str] = {
    "DA": "DAY_AHEAD",
    "DAY_AHEAD": "DAY_AHEAD",
    "DAY-AHEAD": "DAY_AHEAD",
    "ID": "INTRADAY",
    "INTRADAY": "INTRADAY",
    "FCR": "FCR",
    "AFRR": "aFRR",
    "MFRR": "mFRR",
    "CONGESTION": "CONGESTION_MANAGEMENT",
    "CONGESTION_MANAGEMENT": "CONGESTION_MANAGEMENT",
    "GOPACS": "CONGESTION_MANAGEMENT",
}

_MARKET_DISPLAY_PREFIX: dict[str, str] = {
    "DAY_AHEAD": "Day-Ahead",
    "INTRADAY": "Intraday",
    "FCR": "FCR",
    "aFRR": "aFRR",
    "mFRR": "mFRR",
    "CONGESTION_MANAGEMENT": "Congestion Management",
}

# Indicative European market price benchmarks (EUR/MWh for energy, EUR/MW/h for reserves).
# Used only when the caller does not pass an explicit ``price_eur_mwh`` series.
_DEFAULT_DA_BASE_EUR_MWH: dict[str, float] = {
    "NL": 85.0,
    "SE": 48.0,
    "BE": 82.0,
}
_DEFAULT_DA_SWING_EUR_MWH: dict[str, float] = {
    "NL": 42.0,
    "SE": 28.0,
    "BE": 38.0,
}
_RESERVE_CAPACITY_RATE_EUR_MW_H: dict[str, dict[str, float]] = {
    "NL": {
        "FCR": 14.5,
        "aFRR": 11.2,
        "mFRR": 6.4,
        "CONGESTION_MANAGEMENT": 22.0,
    },
    "SE": {
        "FCR": 16.0,
        "aFRR": 12.0,
        "mFRR": 7.0,
        "CONGESTION_MANAGEMENT": 18.0,
    },
    "BE": {
        "FCR": 13.5,
        "aFRR": 10.5,
        "mFRR": 6.0,
        "CONGESTION_MANAGEMENT": 19.0,
    },
}

_DEFAULT_RESPONSE_TIME_S: dict[str, float] = {
    "BESS": 2.0,
    "SOLAR_PV": 5.0,
    "EV_CHARGER": 10.0,
    "HEAT_PUMP": 60.0,
    "THERMAL_STORAGE": 60.0,
    "BOILER": 120.0,
    "CHP": 300.0,
    "P2X": 15.0,
    "SOLAR_THERMAL": 900.0,
}

# Default relative forecast uncertainty std-dev fraction per DER type.
_DEFAULT_SIGMA_FRACTION: dict[str, float] = {
    "BESS": 0.05,
    "SOLAR_PV": 0.12,
    "EV_CHARGER": 0.08,
    "HEAT_PUMP": 0.06,
    "THERMAL_STORAGE": 0.05,
    "CHP": 0.04,
    "BOILER": 0.05,
    "P2X": 0.05,
}


@dataclass(frozen=True)
class AssetRecord:
    """Lightweight DB-independent view of an energy asset for pure service logic."""

    id: int
    name: str
    asset_type: AssetType
    capacity_kw: float
    storage_kwh: float | None = None
    efficiency: float | None = None
    building_id: int | None = None
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class EnvironmentContext:
    """Lightweight DB-independent view of an environment for pure service logic."""

    id: int
    name: str
    country: Country
    building_count: int
    weather_data: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None


def _round4(value: float) -> float:
    return round(float(value), 4)


def _round2(value: float) -> float:
    return round(float(value), 2)


def _product_code_for_service(service_key: str, country: Country) -> str:
    if service_key == "DAY_AHEAD":
        return "DA"
    if service_key == "INTRADAY":
        return "ID"
    if service_key == "CONGESTION_MANAGEMENT":
        return "GOPACS" if country == Country.NL else "CONGESTION"
    return service_key


def _market_display_name(service_key: str, operator: str) -> str:
    prefix = _MARKET_DISPLAY_PREFIX.get(service_key, service_key)
    return f"{prefix} ({operator})"


def _normalize_requested_services(products: Sequence[str] | None) -> list[str]:
    if not products:
        return list(_SERVICE_ORDER)
    selected: list[str] = []
    seen: set[str] = set()
    for raw in products:
        key = raw.strip().upper()
        canonical = _PRODUCT_CODE_ALIASES.get(key)
        if canonical is None:
            valid = ", ".join(sorted(_PRODUCT_CODE_ALIASES))
            raise ValueError(f"Unsupported market product '{raw}'. Supported: {valid}")
        if canonical not in seen:
            seen.add(canonical)
            selected.append(canonical)
    return selected


def _diurnal_pv_series(
    capacity_kw: float,
    horizon_steps: int,
    dt_hours: float,
) -> list[float]:
    """Deterministic diurnal solar irradiance curve (clear-sky 06:00–18:00)."""
    out: list[float] = []
    for step in range(horizon_steps):
        hour = (step * dt_hours) % 24.0
        if 6.0 < hour < 18.0:
            factor = math.sin(math.pi * (hour - 6.0) / 12.0)
            out.append(round(0.85 * capacity_kw * factor, 4))
        else:
            out.append(0.0)
    return out


def _ev_connected_mask(horizon_steps: int, dt_hours: float) -> list[bool]:
    """Deterministic EV availability mask (connected overnight + evening/workday)."""
    mask: list[bool] = []
    for step in range(horizon_steps):
        hour = (step * dt_hours) % 24.0
        # Plugged in overnight (00:00-08:00), midday workplace (10:00-15:00), evening (17:00-24:00)
        connected = hour < 8.0 or (10.0 <= hour < 15.0) or hour >= 17.0
        mask.append(connected)
    return mask


def _outdoor_temp_series(
    horizon_steps: int,
    dt_hours: float,
    weather_data: dict[str, Any] | None,
) -> list[float]:
    """Extract outdoor temperature profile from environment weather or fallback."""
    if isinstance(weather_data, dict):
        hourly = weather_data.get("hourly_temperatures")
        if isinstance(hourly, list) and len(hourly) > 0:
            temps: list[float] = []
            for step in range(horizon_steps):
                hour_idx = int(step * dt_hours) % len(hourly)
                raw_val = hourly[hour_idx]
                if isinstance(raw_val, (int, float)) and math.isfinite(float(raw_val)):
                    temps.append(float(raw_val))
                else:
                    temps.append(10.0)
            return temps
    return [
        round(
            10.0 + 4.0 * math.sin(math.pi * (((step * dt_hours) % 24.0) - 8.0) / 12.0),
            2,
        )
        for step in range(horizon_steps)
    ]


def _default_price_series(
    country: Country,
    horizon_steps: int,
    dt_hours: float,
) -> list[float]:
    """Indicative European diurnal day-ahead electricity price curve (EUR/MWh)."""
    base = _DEFAULT_DA_BASE_EUR_MWH[country.value]
    swing = _DEFAULT_DA_SWING_EUR_MWH[country.value]
    prices: list[float] = []
    for step in range(horizon_steps):
        hour = (step * dt_hours) % 24.0
        # Morning ramp (~08:00), midday solar dip (~13:00), evening peak (~19:00)
        morning = 0.45 * math.exp(-((hour - 8.5) ** 2) / 5.0)
        solar_dip = -0.65 * math.exp(-((hour - 13.0) ** 2) / 6.0)
        evening_peak = 1.0 * math.exp(-((hour - 19.0) ** 2) / 5.5)
        night_valley = -0.55 * math.exp(-((hour - 3.0) ** 2) / 7.0)
        price = base + swing * (morning + solar_dip + evening_peak + night_valley)
        prices.append(round(max(5.0, price), 2))
    return prices


def _safe_float(
    metadata: dict[str, Any],
    key: str,
    default: float,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
) -> float:
    raw = metadata.get(key)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return default
    val = float(raw)
    if not math.isfinite(val):
        return default
    if min_val is not None and val < min_val:
        return default
    if max_val is not None and val > max_val:
        return default
    return val


def translate_asset_to_market_input(
    asset: AssetRecord,
    *,
    horizon_steps: int,
    dt_hours: float,
) -> dict[str, Any] | None:
    """Translate a real DB ``AssetRecord`` into a ``flexibility_market`` asset dict.

    Returns ``None`` for passive non-electrical assets (e.g. uncoupled
    ``SOLAR_THERMAL`` collectors) so no fake electrical flexibility is fabricated.
    """
    meta = asset.metadata if isinstance(asset.metadata, dict) else {}
    cap_kw = max(0.0, float(asset.capacity_kw))
    asset_id = str(asset.id)

    if cap_kw <= 0.0:
        return None

    eff = (
        float(asset.efficiency)
        if asset.efficiency is not None and 0.0 < float(asset.efficiency) <= 1.0
        else 0.92
    )
    flex_subtype = str(meta.get("flex_subtype", "")).strip().upper()

    if asset.asset_type == AssetType.BATTERY or flex_subtype == "BESS":
        energy_kwh = (
            float(asset.storage_kwh)
            if asset.storage_kwh is not None and float(asset.storage_kwh) > 0.0
            else cap_kw * 2.0
        )
        eta_side = math.sqrt(eff)
        sigma = _safe_float(
            meta,
            "uncertainty_std_kw",
            cap_kw * _DEFAULT_SIGMA_FRACTION["BESS"],
            min_val=0.0,
        )
        return {
            "asset_id": asset_id,
            "name": asset.name,
            "asset_type": "BESS",
            "capacity_kw": cap_kw,
            "energy_capacity_kwh": energy_kwh,
            "min_soc": _safe_float(meta, "min_soc", 0.10, min_val=0.0, max_val=0.9),
            "max_soc": _safe_float(meta, "max_soc", 0.90, min_val=0.1, max_val=1.0),
            "initial_soc": _safe_float(
                meta, "initial_soc", 0.50, min_val=0.1, max_val=0.9
            ),
            "charge_efficiency": eta_side,
            "discharge_efficiency": eta_side,
            "response_time_s": _safe_float(
                meta, "response_time_s", _DEFAULT_RESPONSE_TIME_S["BESS"], min_val=0.0
            ),
            "uncertainty_std_kw": sigma,
        }

    if asset.asset_type == AssetType.SOLAR_PV:
        avail = _diurnal_pv_series(cap_kw, horizon_steps, dt_hours)
        # Baseline is uncurtailed solar output -> provides downward curtailment flex.
        sigma_series = [
            round(val * _DEFAULT_SIGMA_FRACTION["SOLAR_PV"], 4) for val in avail
        ]
        return {
            "asset_id": asset_id,
            "name": asset.name,
            "asset_type": "SOLAR_PV",
            "capacity_kw": cap_kw,
            "available_power_kw": avail,
            "baseline_power_kw": avail,
            "min_power_kw": 0.0,
            "response_time_s": _safe_float(
                meta,
                "response_time_s",
                _DEFAULT_RESPONSE_TIME_S["SOLAR_PV"],
                min_val=0.0,
            ),
            "uncertainty_std_kw": sigma_series,
        }

    if asset.asset_type == AssetType.EV_CHARGER:
        connected = _ev_connected_mask(horizon_steps, dt_hours)
        availability = [1.0 if is_conn else 0.0 for is_conn in connected]
        baseline = [
            round(0.45 * cap_kw, 4) if is_conn else 0.0 for is_conn in connected
        ]
        v2g_enabled = bool(meta.get("v2g_enabled", False))
        energy_kwh = (
            float(asset.storage_kwh)
            if asset.storage_kwh is not None and float(asset.storage_kwh) > 0.0
            else cap_kw * 4.0
        )
        sigma = _safe_float(
            meta,
            "uncertainty_std_kw",
            cap_kw * _DEFAULT_SIGMA_FRACTION["EV_CHARGER"],
            min_val=0.0,
        )
        sigma_series = [sigma if is_conn else 0.0 for is_conn in connected]
        return {
            "asset_id": asset_id,
            "name": asset.name,
            "asset_type": "EV_CHARGER",
            "capacity_kw": cap_kw,
            "baseline_power_kw": baseline,
            "availability": availability,
            "v2g_enabled": v2g_enabled,
            "v2g_power_kw": cap_kw if v2g_enabled else 0.0,
            "energy_capacity_kwh": energy_kwh,
            "min_soc": _safe_float(meta, "min_soc", 0.20, min_val=0.0, max_val=0.9),
            "max_soc": _safe_float(meta, "max_soc", 0.90, min_val=0.1, max_val=1.0),
            "initial_soc": _safe_float(
                meta, "initial_soc", 0.55, min_val=0.2, max_val=0.9
            ),
            "response_time_s": _safe_float(
                meta,
                "response_time_s",
                _DEFAULT_RESPONSE_TIME_S["EV_CHARGER"],
                min_val=0.0,
            ),
            "uncertainty_std_kw": sigma_series,
        }

    if asset.asset_type == AssetType.HEAT_PUMP:
        # Diurnal thermal baseline: higher load in cold morning/evening hours.
        baseline = []
        for step in range(horizon_steps):
            hour = (step * dt_hours) % 24.0
            load_frac = 0.48 if (hour < 9.0 or hour >= 17.0) else 0.32
            baseline.append(round(cap_kw * load_frac, 4))
        thermal_cap = (
            float(asset.storage_kwh)
            if asset.storage_kwh is not None and float(asset.storage_kwh) > 0.0
            else cap_kw * 2.5
        )
        sigma = _safe_float(
            meta,
            "uncertainty_std_kw",
            cap_kw * _DEFAULT_SIGMA_FRACTION["HEAT_PUMP"],
            min_val=0.0,
        )
        return {
            "asset_id": asset_id,
            "name": asset.name,
            "asset_type": "HEAT_PUMP",
            "capacity_kw": cap_kw,
            "baseline_power_kw": baseline,
            "min_modulation_fraction": _safe_float(
                meta, "min_modulation_fraction", 0.0, min_val=0.0, max_val=0.5
            ),
            "thermal_energy_capacity_kwh": thermal_cap,
            "min_soc": 0.20,
            "max_soc": 0.85,
            "initial_soc": 0.50,
            "response_time_s": _safe_float(
                meta,
                "response_time_s",
                _DEFAULT_RESPONSE_TIME_S["HEAT_PUMP"],
                min_val=0.0,
            ),
            "uncertainty_std_kw": sigma,
        }

    if asset.asset_type == AssetType.CHP:
        sigma = _safe_float(
            meta,
            "uncertainty_std_kw",
            cap_kw * _DEFAULT_SIGMA_FRACTION["CHP"],
            min_val=0.0,
        )
        return {
            "asset_id": asset_id,
            "name": asset.name,
            "asset_type": "CHP",
            "capacity_kw": cap_kw,
            "baseline_power_kw": round(0.50 * cap_kw, 4),
            "min_modulation_fraction": _safe_float(
                meta, "min_modulation_fraction", 0.30, min_val=0.0, max_val=0.9
            ),
            "response_time_s": _safe_float(
                meta, "response_time_s", _DEFAULT_RESPONSE_TIME_S["CHP"], min_val=0.0
            ),
            "uncertainty_std_kw": sigma,
        }

    if asset.asset_type == AssetType.BOILER:
        mapped_type = "P2X" if flex_subtype == "P2X" else "BOILER"
        sigma = _safe_float(
            meta,
            "uncertainty_std_kw",
            cap_kw * _DEFAULT_SIGMA_FRACTION[mapped_type],
            min_val=0.0,
        )
        return {
            "asset_id": asset_id,
            "name": asset.name,
            "asset_type": mapped_type,
            "capacity_kw": cap_kw,
            "baseline_power_kw": round(0.40 * cap_kw, 4),
            "response_time_s": _safe_float(
                meta,
                "response_time_s",
                _DEFAULT_RESPONSE_TIME_S[mapped_type],
                min_val=0.0,
            ),
            "uncertainty_std_kw": sigma,
        }

    if asset.asset_type == AssetType.SOLAR_THERMAL:
        # Only electrically coupled thermal storage provides grid electrical flex.
        if (
            flex_subtype == "THERMAL_STORAGE"
            and asset.storage_kwh is not None
            and float(asset.storage_kwh) > 0.0
        ):
            sigma = _safe_float(
                meta,
                "uncertainty_std_kw",
                cap_kw * _DEFAULT_SIGMA_FRACTION["THERMAL_STORAGE"],
                min_val=0.0,
            )
            return {
                "asset_id": asset_id,
                "name": asset.name,
                "asset_type": "THERMAL_STORAGE",
                "capacity_kw": cap_kw,
                "energy_capacity_kwh": float(asset.storage_kwh),
                "cop": _safe_float(meta, "cop", 3.0, min_val=0.5, max_val=8.0),
                "response_time_s": _safe_float(
                    meta,
                    "response_time_s",
                    _DEFAULT_RESPONSE_TIME_S["THERMAL_STORAGE"],
                    min_val=0.0,
                ),
                "uncertainty_std_kw": sigma,
            }
        return None

    return None


def translate_asset_to_envelope_input(
    asset: AssetRecord,
    *,
    horizon_steps: int,
    dt_hours: float,
    outdoor_temp_c: list[float],
) -> dict[str, Any] | None:
    """Translate a real DB ``AssetRecord`` into a KER4.2 ``flexibility_envelope`` DER spec."""
    meta = asset.metadata if isinstance(asset.metadata, dict) else {}
    cap_kw = max(0.0, float(asset.capacity_kw))
    if cap_kw <= 0.0:
        return None

    asset_id = f"asset_{asset.id}"
    eff = (
        float(asset.efficiency)
        if asset.efficiency is not None and 0.0 < float(asset.efficiency) <= 1.0
        else 0.92
    )

    if asset.asset_type == AssetType.BATTERY:
        energy_kwh = (
            float(asset.storage_kwh)
            if asset.storage_kwh is not None and float(asset.storage_kwh) > 0.0
            else cap_kw * 2.0
        )
        eta_side = math.sqrt(eff)
        min_soc_frac = _safe_float(meta, "min_soc", 0.10, min_val=0.0, max_val=0.45)
        max_soc_frac = _safe_float(meta, "max_soc", 0.90, min_val=0.55, max_val=1.0)
        init_soc_frac = _safe_float(
            meta, "initial_soc", 0.50, min_val=min_soc_frac, max_val=max_soc_frac
        )
        sigma = _safe_float(
            meta,
            "uncertainty_std_kw",
            cap_kw * _DEFAULT_SIGMA_FRACTION["BESS"],
            min_val=0.0,
        )
        return {
            "asset_id": asset_id,
            "asset_type": "BESS",
            "horizon": horizon_steps,
            "dt_hours": dt_hours,
            "p_charge_max_kw": cap_kw,
            "p_discharge_max_kw": cap_kw,
            "soc_min_kwh": energy_kwh * min_soc_frac,
            "soc_max_kwh": energy_kwh * max_soc_frac,
            "soc_initial_kwh": energy_kwh * init_soc_frac,
            "eta_charge": eta_side,
            "eta_discharge": eta_side,
            "sigma_kw": sigma,
        }

    if asset.asset_type == AssetType.EV_CHARGER:
        connected = _ev_connected_mask(horizon_steps, dt_hours)
        if not any(connected):
            return None
        energy_kwh = (
            float(asset.storage_kwh)
            if asset.storage_kwh is not None and float(asset.storage_kwh) > 0.0
            else cap_kw * 4.0
        )
        v2g_enabled = bool(meta.get("v2g_enabled", False))
        sigma = _safe_float(
            meta,
            "uncertainty_std_kw",
            cap_kw * _DEFAULT_SIGMA_FRACTION["EV_CHARGER"],
            min_val=0.0,
        )
        return {
            "asset_id": asset_id,
            "asset_type": "EV_V2G",
            "horizon": horizon_steps,
            "dt_hours": dt_hours,
            "p_charge_max_kw": cap_kw,
            "p_v2g_max_kw": cap_kw if v2g_enabled else 0.0,
            "battery_capacity_kwh": energy_kwh,
            "soc_min_kwh": 0.20 * energy_kwh,
            "soc_max_kwh": 0.90 * energy_kwh,
            "soc_initial_kwh": 0.55 * energy_kwh,
            "target_soc_kwh": 0.55 * energy_kwh,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "connected": connected,
            "sigma_kw": [sigma if c else 0.0 for c in connected],
        }

    if asset.asset_type == AssetType.SOLAR_PV:
        avail = _diurnal_pv_series(cap_kw, horizon_steps, dt_hours)
        return {
            "asset_id": asset_id,
            "asset_type": "CURTAILABLE_PV",
            "horizon": horizon_steps,
            "dt_hours": dt_hours,
            "available_pv_kw": avail,
            "sigma_kw": [
                round(val * _DEFAULT_SIGMA_FRACTION["SOLAR_PV"], 4) for val in avail
            ],
        }

    if asset.asset_type == AssetType.HEAT_PUMP:
        cop = _safe_float(meta, "cop", 3.5, min_val=1.5, max_val=6.0)
        # Size RC thermal parameters so the rated HP can comfortably maintain 19–22°C.
        max_dt_c = max((max(22.0 - t, 1.0) for t in outdoor_temp_c), default=12.0)
        g_th = max(0.05, (0.55 * cap_kw * cop) / max_dt_c)
        c_th = max(1.0, g_th * 6.0)  # 6-hour thermal time constant
        sigma = _safe_float(
            meta,
            "uncertainty_std_kw",
            cap_kw * _DEFAULT_SIGMA_FRACTION["HEAT_PUMP"],
            min_val=0.0,
        )
        return {
            "asset_id": asset_id,
            "asset_type": "HEAT_PUMP_TCL",
            "horizon": horizon_steps,
            "dt_hours": dt_hours,
            "thermal_capacitance_kwh_per_c": c_th,
            "thermal_conductance_kw_per_c": g_th,
            "cop": cop,
            "p_elec_min_kw": 0.0,
            "p_elec_max_kw": cap_kw,
            "outdoor_temp_c": outdoor_temp_c,
            "t_min_c": 19.0,
            "t_max_c": 22.0,
            "t_initial_c": 20.5,
            "sigma_kw": sigma,
        }

    return None


def _expand_optional_sigma(
    forecast_sigma_kw: float | list[float] | None,
    horizon_steps: int,
) -> list[float]:
    if forecast_sigma_kw is None:
        return [0.0] * horizon_steps
    if isinstance(forecast_sigma_kw, (int, float)):
        return [float(forecast_sigma_kw)] * horizon_steps
    if len(forecast_sigma_kw) != horizon_steps:
        raise ValueError(
            f"forecast_sigma_kw length ({len(forecast_sigma_kw)}) "
            f"must match horizon_steps ({horizon_steps})"
        )
    return [float(v) for v in forecast_sigma_kw]


def _compute_cumulative_energy_headroom(
    *,
    p_up_kw: list[float],
    p_down_kw: list[float],
    nominal_up_kw: list[float],
    nominal_down_kw: list[float],
    per_asset_raw: list[dict[str, Any]],
    dt_hours: float,
) -> tuple[list[float], list[float]]:
    """Compute physically-bounded cumulative energy headroom series ``(e_up_kwh, e_down_kwh)``.

    Storage-limited assets cap their cumulative contribution at their usable SoC
    headroom; power-only assets accumulate ``p * dt_hours``. Results are scaled
    by the conservative-to-nominal ratio so higher confidence tightens energy
    headroom monotonically.
    """
    n = len(p_up_kw)
    if n == 0:
        return [], []
    if not per_asset_raw:
        return [0.0] * n, [0.0] * n

    e_up_total = [0.0] * n
    e_down_total = [0.0] * n

    for asset_entry in per_asset_raw:
        a_up: list[float] = asset_entry.get("nominal_flex_up_kw", [0.0] * n)
        a_dn: list[float] = asset_entry.get("nominal_flex_down_kw", [0.0] * n)
        cap_e_up = asset_entry.get("available_energy_up_kwh")
        cap_e_dn = asset_entry.get("available_energy_down_kwh")

        running_up = 0.0
        running_dn = 0.0
        for t in range(n):
            scale_u = (p_up_kw[t] / nominal_up_kw[t]) if nominal_up_kw[t] > 0.0 else 0.0
            scale_d = (
                (p_down_kw[t] / nominal_down_kw[t]) if nominal_down_kw[t] > 0.0 else 0.0
            )
            running_up += a_up[t] * scale_u * dt_hours
            running_dn += a_dn[t] * scale_d * dt_hours

            eff_up = (
                min(running_up, float(cap_e_up) * scale_u)
                if cap_e_up is not None
                else running_up
            )
            eff_dn = (
                min(running_dn, float(cap_e_dn) * scale_d)
                if cap_e_dn is not None
                else running_dn
            )
            e_up_total[t] += eff_up
            e_down_total[t] += eff_dn

    return [_round4(v) for v in e_up_total], [_round4(v) for v in e_down_total]


def _run_ker42_envelope_summary(
    *,
    assets: Sequence[AssetRecord],
    horizon_steps: int,
    dt_hours: float,
    confidence_level: float,
    sigma_series: list[float],
    outdoor_temp_c: list[float],
) -> dict[str, Any] | None:
    """Run ``flexibility_envelope.aggregate_flexibility_regions`` on compatible DERs."""
    der_specs: list[dict[str, Any]] = []
    for asset in assets:
        spec = translate_asset_to_envelope_input(
            asset,
            horizon_steps=horizon_steps,
            dt_hours=dt_hours,
            outdoor_temp_c=outdoor_temp_c,
        )
        if spec is not None:
            der_specs.append(spec)

    if not der_specs:
        return None

    try:
        agg = aggregate_flexibility_regions(
            {
                "ders": der_specs,
                "confidence_level": confidence_level,
                "sigma_kw": sigma_series,
            }
        )
    except ValueError:
        # Retry excluding thermal RC specs if extreme outdoor temp made RC bounds infeasible.
        non_thermal = [d for d in der_specs if d["asset_type"] != "HEAT_PUMP_TCL"]
        if not non_thermal:
            return None
        agg = aggregate_flexibility_regions(
            {
                "ders": non_thermal,
                "confidence_level": confidence_level,
                "sigma_kw": sigma_series,
            }
        )

    return {
        "sign_convention": agg["sign_convention"],
        "horizon": agg["horizon"],
        "dt_hours": agg["dt_hours"],
        "n_ders": agg["n_ders"],
        "asset_ids": agg["asset_ids"],
        "confidence_level": agg["confidence_level"],
        "z_score": _round4(float(agg["z_score"])),
        "allocation_policy": agg["allocation_policy"],
        "inner_subset_of_outer": agg["inner_subset_of_outer"],
        "stochastic_feasible": agg["stochastic_feasible"],
        "inner_to_outer_power_ratio": _round4(float(agg["inner_to_outer_power_ratio"])),
        "inner_to_outer_energy_ratio": _round4(
            float(agg["inner_to_outer_energy_ratio"])
        ),
        "outer_flex_volume_kwh": _round4(float(agg["outer_flex_volume_kwh"])),
        "inner_flex_volume_kwh": _round4(float(agg["inner_flex_volume_kwh"])),
        "stochastic_flex_volume_kwh": _round4(float(agg["stochastic_flex_volume_kwh"])),
        "p_inner_min_kw": [_round4(float(v)) for v in agg["p_inner_min_kw"]],
        "p_inner_max_kw": [_round4(float(v)) for v in agg["p_inner_max_kw"]],
        "p_stoch_min_kw": [_round4(float(v)) for v in agg["p_stoch_min_kw"]],
        "p_stoch_max_kw": [_round4(float(v)) for v in agg["p_stoch_max_kw"]],
    }


def compute_environment_flexibility_region(
    *,
    env: EnvironmentContext,
    assets: Sequence[AssetRecord],
    horizon_steps: int = 96,
    dt_hours: float = 0.25,
    confidence_level: float = 0.90,
    forecast_sigma_kw: float | list[float] | None = None,
    grid_limit_kw: float | None = None,
    country_override: Country | None = None,
) -> FlexibilityRegionResponse:
    """Pure service orchestrator computing the conservative Flexibility Region (KER4.2)."""
    country = country_override or env.country
    sigma_series = _expand_optional_sigma(forecast_sigma_kw, horizon_steps)
    outdoor_temp_c = _outdoor_temp_series(horizon_steps, dt_hours, env.weather_data)

    market_assets: list[dict[str, Any]] = []
    asset_by_id: dict[str, AssetRecord] = {}
    for asset in assets:
        asset_by_id[str(asset.id)] = asset
        translated = translate_asset_to_market_input(
            asset,
            horizon_steps=horizon_steps,
            dt_hours=dt_hours,
        )
        if translated is not None:
            market_assets.append(translated)

    # Determine site grid import/export limits from explicit override or environment metadata.
    env_meta = env.metadata if isinstance(env.metadata, dict) else {}
    grid_import_limit = grid_limit_kw
    grid_export_limit = grid_limit_kw
    if grid_import_limit is None and isinstance(
        env_meta.get("grid_import_limit_kw"), (int, float)
    ):
        grid_import_limit = max(0.0, float(env_meta["grid_import_limit_kw"]))
    if grid_export_limit is None and isinstance(
        env_meta.get("grid_export_limit_kw"), (int, float)
    ):
        grid_export_limit = max(0.0, float(env_meta["grid_export_limit_kw"]))

    # Run KER4.2 inner/stochastic envelope verification across envelope-compatible DERs.
    envelope_summary = _run_ker42_envelope_summary(
        assets=assets,
        horizon_steps=horizon_steps,
        dt_hours=dt_hours,
        confidence_level=confidence_level,
        sigma_series=sigma_series,
        outdoor_temp_c=outdoor_temp_c,
    )

    # Compute exact per-step effective uncertainty sigma to feed chance-constrained margin.
    # Because probit(confidence_level) is strictly increasing on (0.5, 1), passing
    # worst_case_margin_kw = z_score * sigma_t (+ KER4.2 inner envelope reserve if any)
    # guarantees strict monotone shrinkage of the conservative envelope as confidence increases.
    z_score = probit(confidence_level)
    effective_sigma: list[float] = []
    for t in range(horizon_steps):
        var_sq = sigma_series[t] ** 2
        for m_asset in market_assets:
            raw_a_std = m_asset.get("uncertainty_std_kw", 0.0)
            if isinstance(raw_a_std, list):
                a_std = float(raw_a_std[t])
            else:
                a_std = float(raw_a_std)
            var_sq += a_std**2
        effective_sigma.append(math.sqrt(var_sq))

    inner_ratio = (
        float(envelope_summary["inner_to_outer_power_ratio"])
        if envelope_summary is not None
        else 1.0
    )
    # Add small geometric inner-envelope safety buffer if KER4.2 inner < outer.
    inner_safety_scale = 1.0 + max(0.0, 1.0 - inner_ratio) * 0.25
    worst_case_margin = [
        round(z_score * s * inner_safety_scale, 6) for s in effective_sigma
    ]

    market_region = compute_flexibility_region(
        {
            "assets": market_assets,
            "horizon_steps": horizon_steps,
            "timestep_minutes": dt_hours * 60.0,
            "confidence_level": confidence_level,
            "uncertainty_std_kw": sigma_series,
            "worst_case_margin_kw": worst_case_margin,
            "reserve_margin_fraction": 0.0,
            "grid_import_limit_kw": grid_import_limit,
            "grid_export_limit_kw": grid_export_limit,
        }
    )

    p_up_kw: list[float] = list(market_region["conservative_flex_up_kw"])
    p_down_kw: list[float] = list(market_region["conservative_flex_down_kw"])
    nominal_up_kw: list[float] = list(market_region["nominal_flex_up_kw"])
    nominal_down_kw: list[float] = list(market_region["nominal_flex_down_kw"])

    e_up_kwh, e_down_kwh = _compute_cumulative_energy_headroom(
        p_up_kw=p_up_kw,
        p_down_kw=p_down_kw,
        nominal_up_kw=nominal_up_kw,
        nominal_down_kw=nominal_down_kw,
        per_asset_raw=market_region["per_asset"],
        dt_hours=dt_hours,
    )

    # Build per-asset contribution breakdown covering every real asset in the environment.
    raw_by_id: dict[str, dict[str, Any]] = {
        str(item["asset_id"]): item for item in market_region["per_asset"]
    }
    raw_peaks_up: dict[int, float] = {}
    raw_peaks_down: dict[int, float] = {}
    raw_energy_up: dict[int, float] = {}
    raw_energy_down: dict[int, float] = {}

    for asset in assets:
        raw = raw_by_id.get(str(asset.id))
        if raw is None:
            raw_peaks_up[asset.id] = 0.0
            raw_peaks_down[asset.id] = 0.0
            raw_energy_up[asset.id] = 0.0
            raw_energy_down[asset.id] = 0.0
            continue

        a_up_series: list[float] = raw["nominal_flex_up_kw"]
        a_dn_series: list[float] = raw["nominal_flex_down_kw"]
        scaled_up = [
            (a_up_series[t] * (p_up_kw[t] / nominal_up_kw[t]))
            if nominal_up_kw[t] > 0.0
            else 0.0
            for t in range(horizon_steps)
        ]
        scaled_dn = [
            (a_dn_series[t] * (p_down_kw[t] / nominal_down_kw[t]))
            if nominal_down_kw[t] > 0.0
            else 0.0
            for t in range(horizon_steps)
        ]
        raw_peaks_up[asset.id] = max(scaled_up, default=0.0)
        raw_peaks_down[asset.id] = max(scaled_dn, default=0.0)
        sum_e_up = sum(scaled_up) * dt_hours
        sum_e_dn = sum(scaled_dn) * dt_hours
        if raw.get("available_energy_up_kwh") is not None:
            sum_e_up = min(sum_e_up, float(raw["available_energy_up_kwh"]))
        if raw.get("available_energy_down_kwh") is not None:
            sum_e_dn = min(sum_e_dn, float(raw["available_energy_down_kwh"]))
        raw_energy_up[asset.id] = sum_e_up
        raw_energy_down[asset.id] = sum_e_dn

    total_peak_up_sum = sum(raw_peaks_up.values())
    total_peak_down_sum = sum(raw_peaks_down.values())

    contributions: list[AssetFlexibilityContribution] = []
    for asset in assets:
        raw = raw_by_id.get(str(asset.id))
        rt_s = (
            float(raw["response_time_s"])
            if raw is not None
            else _DEFAULT_RESPONSE_TIME_S.get(asset.asset_type.value, 900.0)
        )
        pk_up = raw_peaks_up[asset.id]
        pk_dn = raw_peaks_down[asset.id]
        contributions.append(
            AssetFlexibilityContribution(
                asset_id=asset.id,
                asset_name=asset.name,
                asset_type=asset.asset_type.value,
                building_id=asset.building_id,
                capacity_kw=_round4(asset.capacity_kw),
                storage_kwh=(
                    _round4(asset.storage_kwh)
                    if asset.storage_kwh is not None
                    else None
                ),
                response_time_s=_round2(rt_s),
                peak_up_kw=_round4(pk_up),
                peak_down_kw=_round4(pk_dn),
                energy_up_kwh=_round4(raw_energy_up[asset.id]),
                energy_down_kwh=_round4(raw_energy_down[asset.id]),
                share_of_up_pct=(
                    _round2((pk_up / total_peak_up_sum) * 100.0)
                    if total_peak_up_sum > 0.0
                    else 0.0
                ),
                share_of_down_pct=(
                    _round2((pk_dn / total_peak_down_sum) * 100.0)
                    if total_peak_down_sum > 0.0
                    else 0.0
                ),
            )
        )

    peak_up_kw = max(p_up_kw, default=0.0)
    peak_down_kw = max(p_down_kw, default=0.0)
    total_up_energy_kwh = e_up_kwh[-1] if e_up_kwh else 0.0
    total_down_energy_kwh = e_down_kwh[-1] if e_down_kwh else 0.0

    raw_region: dict[str, Any] = {
        "market_region": market_region,
        "envelope_region": envelope_summary,
    }

    return FlexibilityRegionResponse(
        environment_id=env.id,
        environment_name=env.name,
        country=country,
        horizon_steps=horizon_steps,
        dt_hours=dt_hours,
        confidence_level=confidence_level,
        asset_count=len(assets),
        building_count=env.building_count,
        p_up_kw=p_up_kw,
        p_down_kw=p_down_kw,
        e_up_kwh=e_up_kwh,
        e_down_kwh=e_down_kwh,
        peak_up_kw=_round4(peak_up_kw),
        peak_down_kw=_round4(peak_down_kw),
        total_up_energy_kwh=_round4(total_up_energy_kwh),
        total_down_energy_kwh=_round4(total_down_energy_kwh),
        per_asset_contributions=contributions,
        raw_region=raw_region,
    )


def _select_best_window(
    series: list[float],
    min_bid_kw: float,
    required_intervals: int,
) -> tuple[list[int], float]:
    """Identify qualifying step indices and sustained power across qualifying blocks."""
    n = len(series)
    if n < required_intervals or required_intervals <= 0:
        return [], 0.0

    qualifying_steps: list[int] = [
        t for t in range(n) if series[t] >= min_bid_kw - 1e-9
    ]
    if len(qualifying_steps) < required_intervals:
        return [], 0.0

    # Find best contiguous block of at least required_intervals
    best_power = 0.0
    for start in range(n - required_intervals + 1):
        block_min = min(series[start : start + required_intervals])
        if block_min > best_power:
            best_power = block_min

    # Keep only steps belonging to at least one qualifying contiguous block
    valid_steps: set[int] = set()
    for start in range(n - required_intervals + 1):
        if min(series[start : start + required_intervals]) >= min_bid_kw - 1e-9:
            for idx in range(start, start + required_intervals):
                valid_steps.add(idx)

    return sorted(valid_steps), best_power


def _build_energy_arbitrage_schedule(
    *,
    p_up_kw: list[float],
    p_down_kw: list[float],
    e_up_cap_kwh: float,
    e_down_cap_kwh: float,
    prices_eur_mwh: list[float],
    dt_hours: float,
    min_bid_kw: float,
    eligible_directions: list[str],
) -> tuple[list[float], list[int], float, float]:
    """Construct an energy-bounded arbitrage dispatch schedule (DA / ID).

    Positive schedule values represent upward flex (discharge/shed at high prices);
    negative values represent downward flex (charge/load increase at low prices).
    """
    n = len(p_up_kw)
    schedule = [0.0] * n
    if n == 0:
        return schedule, [], 0.0, 0.0

    sorted_prices = sorted(prices_eur_mwh)
    low_thresh = sorted_prices[max(0, int(0.25 * (n - 1)))]
    high_thresh = sorted_prices[min(n - 1, int(0.75 * (n - 1)))]

    rem_e_up = max(0.0, e_up_cap_kwh)
    rem_e_down = max(0.0, e_down_cap_kwh)
    active_steps: list[int] = []

    # Allocate upward dispatch to highest-price intervals first
    if "up" in eligible_directions:
        high_indices = sorted(
            [
                t
                for t in range(n)
                if prices_eur_mwh[t] >= high_thresh and p_up_kw[t] >= min_bid_kw - 1e-9
            ],
            key=lambda idx: prices_eur_mwh[idx],
            reverse=True,
        )
        for t in high_indices:
            if rem_e_up <= 1e-6:
                break
            max_p = min(p_up_kw[t], rem_e_up / dt_hours)
            if max_p >= min_bid_kw - 1e-9:
                schedule[t] = _round4(max_p)
                rem_e_up -= max_p * dt_hours
                active_steps.append(t)

    # Allocate downward dispatch to lowest-price intervals first
    if "down" in eligible_directions:
        low_indices = sorted(
            [
                t
                for t in range(n)
                if prices_eur_mwh[t] <= low_thresh
                and p_down_kw[t] >= min_bid_kw - 1e-9
                and schedule[t] == 0.0
            ],
            key=lambda idx: prices_eur_mwh[idx],
        )
        for t in low_indices:
            if rem_e_down <= 1e-6:
                break
            max_p = min(p_down_kw[t], rem_e_down / dt_hours)
            if max_p >= min_bid_kw - 1e-9:
                schedule[t] = _round4(-max_p)
                rem_e_down -= max_p * dt_hours
                active_steps.append(t)

    offered_energy_kwh = sum(abs(p) * dt_hours for p in schedule)
    # Gross arbitrage revenue: sum(p_up * price) - sum(p_down * price) when bidirectional,
    # or incremental spread over average price when unidirectional.
    mean_price = sum(prices_eur_mwh) / n
    gross_rev = 0.0
    for t in range(n):
        if schedule[t] > 0.0:
            spread = max(0.0, prices_eur_mwh[t] - mean_price)
            gross_rev += schedule[t] * dt_hours * (spread / 1000.0)
        elif schedule[t] < 0.0:
            spread = max(0.0, mean_price - prices_eur_mwh[t])
            gross_rev += (-schedule[t]) * dt_hours * (spread / 1000.0)

    return (
        schedule,
        sorted(set(active_steps)),
        _round4(offered_energy_kwh),
        _round2(gross_rev),
    )


def generate_environment_market_offers(
    *,
    env: EnvironmentContext,
    assets: Sequence[AssetRecord],
    country_override: Country | None = None,
    horizon_steps: int = 96,
    dt_hours: float = 0.25,
    confidence_level: float = 0.90,
    forecast_sigma_kw: float | list[float] | None = None,
    grid_limit_kw: float | None = None,
    products: Sequence[str] | None = None,
    price_eur_mwh: list[float] | None = None,
) -> MarketOffersResponse:
    """Compute Flexibility Region, evaluate NL/SE/BE eligibility, and generate offers."""
    country = country_override or env.country
    selected_services = _normalize_requested_services(products)

    if price_eur_mwh is not None:
        if len(price_eur_mwh) != horizon_steps:
            raise ValueError(
                f"price_eur_mwh length ({len(price_eur_mwh)}) "
                f"must match horizon_steps ({horizon_steps})"
            )
        prices = list(price_eur_mwh)
    else:
        prices = _default_price_series(country, horizon_steps, dt_hours)

    region = compute_environment_flexibility_region(
        env=env,
        assets=assets,
        horizon_steps=horizon_steps,
        dt_hours=dt_hours,
        confidence_level=confidence_level,
        forecast_sigma_kw=forecast_sigma_kw,
        grid_limit_kw=grid_limit_kw,
        country_override=country,
    )

    market_region: dict[str, Any] = region.raw_region["market_region"]
    has_flexible_assets = len(market_region.get("per_asset", [])) > 0
    eligibility = evaluate_market_eligibility(market_region, country.value)
    services_map: dict[str, dict[str, Any]] = eligibility["services"]

    offers: list[FlexOfferItem] = []
    for service_key in selected_services:
        svc = services_map[service_key]
        reqs = svc["requirements"]
        operator = str(svc["operator"])
        product_code = _product_code_for_service(service_key, country)
        market_name = _market_display_name(service_key, operator)
        min_bid_kw = float(reqs["min_bid_kw"])
        min_bid_mw = _round4(min_bid_kw / 1000.0)
        symmetric_required = bool(reqs["symmetric_required"])
        required_intervals = int(reqs["required_intervals"])
        eligible_directions: list[str] = list(svc["eligible_directions"])

        is_eligible = bool(svc["eligible"]) and has_flexible_assets
        reasons: list[str] = []
        if not has_flexible_assets:
            reasons.append("No flexible assets configured in environment")
        for msg in svc["unmet_requirements"]:
            if msg not in reasons:
                reasons.append(str(msg))

        if not is_eligible:
            offers.append(
                FlexOfferItem(
                    product_code=product_code,
                    service_key=service_key,
                    market_name=market_name,
                    operator=operator,
                    eligible=False,
                    eligible_directions=[],
                    ineligibility_reasons=reasons,
                    min_bid_mw=min_bid_mw,
                    symmetric_required=symmetric_required,
                    max_activation_time_s=float(reqs["max_activation_time_s"]),
                    min_sustained_minutes=float(reqs["min_sustained_minutes"]),
                    offered_up_kw=0.0,
                    offered_down_kw=0.0,
                    offered_energy_kwh=0.0,
                    estimated_revenue_eur=0.0,
                    activation_window_steps=[],
                    dispatch_schedule_kw=[0.0] * horizon_steps,
                )
            )
            continue

        q_up = float(svc["qualified_flex_up_kw"])
        q_down = float(svc["qualified_flex_down_kw"])
        q_sym = float(svc["qualified_symmetric_kw"])

        if symmetric_required:
            offered_up_kw = _round4(q_sym)
            offered_down_kw = _round4(q_sym)
        else:
            offered_up_kw = _round4(q_up) if "up" in eligible_directions else 0.0
            offered_down_kw = _round4(q_down) if "down" in eligible_directions else 0.0

        if service_key in ("DAY_AHEAD", "INTRADAY"):
            schedule, window_steps, offered_energy_kwh, base_rev = (
                _build_energy_arbitrage_schedule(
                    p_up_kw=region.p_up_kw,
                    p_down_kw=region.p_down_kw,
                    e_up_cap_kwh=region.total_up_energy_kwh,
                    e_down_cap_kwh=region.total_down_energy_kwh,
                    prices_eur_mwh=prices,
                    dt_hours=dt_hours,
                    min_bid_kw=min_bid_kw,
                    eligible_directions=eligible_directions,
                )
            )
            # Intraday captures slightly higher volatility spread than Day-Ahead.
            revenue_eur = _round2(
                base_rev * (1.15 if service_key == "INTRADAY" else 1.0)
            )
        else:
            # Reserve / congestion products: commit sustained power over qualifying blocks.
            if symmetric_required:
                sym_series = [
                    min(u, d)
                    for u, d in zip(region.p_up_kw, region.p_down_kw, strict=True)
                ]
                window_steps, _ = _select_best_window(
                    sym_series, min_bid_kw, required_intervals
                )
                commit_kw = offered_up_kw
            else:
                # Choose dominant qualified direction series for window detection.
                if offered_up_kw >= offered_down_kw:
                    window_steps, _ = _select_best_window(
                        region.p_up_kw, min_bid_kw, required_intervals
                    )
                    commit_kw = offered_up_kw
                else:
                    window_steps, _ = _select_best_window(
                        region.p_down_kw, min_bid_kw, required_intervals
                    )
                    commit_kw = -offered_down_kw

            if service_key == "CONGESTION_MANAGEMENT" and len(window_steps) > 0:
                # Focus congestion offer on peak grid-stress hours (max 4 hours/day).
                max_cong_steps = max(required_intervals, int(round(4.0 / dt_hours)))
                window_steps = sorted(
                    window_steps,
                    key=lambda t: prices[t],
                    reverse=True,
                )[:max_cong_steps]
                window_steps.sort()

            step_set = set(window_steps)
            schedule = [
                _round4(commit_kw) if t in step_set else 0.0
                for t in range(horizon_steps)
            ]
            active_hours = len(window_steps) * dt_hours
            offered_mw = abs(commit_kw) / 1000.0
            rate = _RESERVE_CAPACITY_RATE_EUR_MW_H[country.value][service_key]
            revenue_eur = _round2(offered_mw * active_hours * rate)
            # Reserve energy headroom bounded by physical portfolio energy headroom.
            raw_energy = abs(commit_kw) * active_hours
            energy_cap = max(region.total_up_energy_kwh, region.total_down_energy_kwh)
            offered_energy_kwh = _round4(min(raw_energy, energy_cap))

        offers.append(
            FlexOfferItem(
                product_code=product_code,
                service_key=service_key,
                market_name=market_name,
                operator=operator,
                eligible=True,
                eligible_directions=eligible_directions,
                ineligibility_reasons=[],
                min_bid_mw=min_bid_mw,
                symmetric_required=symmetric_required,
                max_activation_time_s=float(reqs["max_activation_time_s"]),
                min_sustained_minutes=float(reqs["min_sustained_minutes"]),
                offered_up_kw=offered_up_kw,
                offered_down_kw=offered_down_kw,
                offered_energy_kwh=offered_energy_kwh,
                estimated_revenue_eur=revenue_eur,
                activation_window_steps=window_steps,
                dispatch_schedule_kw=schedule,
            )
        )

    # Build non-overlapping recommended revenue stack without double-counting power headroom.
    remaining_up = region.peak_up_kw
    remaining_down = region.peak_down_kw
    recommended_stack: list[RecommendedStackItem] = []

    eligible_offers = [offer for offer in offers if offer.eligible]
    eligible_offers_ranked = sorted(
        eligible_offers,
        key=lambda o: (
            o.estimated_revenue_eur / max(o.offered_up_kw, o.offered_down_kw, 1.0),
            o.estimated_revenue_eur,
        ),
        reverse=True,
    )

    for offer in eligible_offers_ranked:
        min_kw = offer.min_bid_mw * 1000.0
        if offer.symmetric_required:
            alloc = min(offer.offered_up_kw, remaining_up, remaining_down)
            if alloc < min_kw - 1e-6:
                continue
            ratio = alloc / offer.offered_up_kw if offer.offered_up_kw > 0.0 else 0.0
            alloc_up = _round4(alloc)
            alloc_down = _round4(alloc)
            remaining_up = max(0.0, remaining_up - alloc)
            remaining_down = max(0.0, remaining_down - alloc)
            stack_rev = _round2(offer.estimated_revenue_eur * ratio)
            rationale = (
                f"Symmetric {offer.product_code} reserve allocation "
                f"({alloc_up:.1f} kW up/down within conservative headroom)"
            )
        else:
            alloc_up_raw = min(offer.offered_up_kw, remaining_up)
            alloc_down_raw = min(offer.offered_down_kw, remaining_down)
            if max(alloc_up_raw, alloc_down_raw) < min_kw - 1e-6:
                continue
            alloc_up = _round4(alloc_up_raw if alloc_up_raw >= min_kw - 1e-6 else 0.0)
            alloc_down = _round4(
                alloc_down_raw if alloc_down_raw >= min_kw - 1e-6 else 0.0
            )
            denom = max(offer.offered_up_kw + offer.offered_down_kw, 1e-9)
            ratio = (alloc_up + alloc_down) / denom
            remaining_up = max(0.0, remaining_up - alloc_up)
            remaining_down = max(0.0, remaining_down - alloc_down)
            stack_rev = _round2(offer.estimated_revenue_eur * min(1.0, ratio))
            rationale = (
                f"Prioritized {offer.product_code} allocation "
                f"({alloc_up:.1f} kW up / {alloc_down:.1f} kW down)"
            )

        recommended_stack.append(
            RecommendedStackItem(
                product_code=offer.product_code,
                service_key=offer.service_key,
                market_name=offer.market_name,
                allocated_up_kw=alloc_up,
                allocated_down_kw=alloc_down,
                estimated_revenue_eur=stack_rev,
                rationale=rationale,
            )
        )

    total_rev = _round2(sum(item.estimated_revenue_eur for item in recommended_stack))

    region_summary = FlexibilityRegionSummary(
        environment_id=region.environment_id,
        environment_name=region.environment_name,
        country=region.country,
        horizon_steps=region.horizon_steps,
        dt_hours=region.dt_hours,
        confidence_level=region.confidence_level,
        asset_count=region.asset_count,
        building_count=region.building_count,
        peak_up_kw=region.peak_up_kw,
        peak_down_kw=region.peak_down_kw,
        total_up_energy_kwh=region.total_up_energy_kwh,
        total_down_energy_kwh=region.total_down_energy_kwh,
        p_up_kw=region.p_up_kw,
        p_down_kw=region.p_down_kw,
        nominal_p_up_kw=list(market_region["nominal_flex_up_kw"]),
        nominal_p_down_kw=list(market_region["nominal_flex_down_kw"]),
        e_up_kwh=region.e_up_kwh,
        e_down_kwh=region.e_down_kwh,
        per_asset_contributions=region.per_asset_contributions,
    )

    return MarketOffersResponse(
        environment_id=env.id,
        environment_name=env.name,
        country=country,
        flexibility_region=region_summary,
        offers=offers,
        eligible_product_count=len(eligible_offers),
        total_estimated_revenue_eur=total_rev,
        recommended_stack=recommended_stack,
    )


def list_market_products(
    country: Country | None = None,
) -> MarketProductsResponse:
    """Return European market product technical eligibility rules per country."""
    raw_by_country = get_market_rules(country.value if country is not None else None)
    by_country: dict[str, list[MarketProductRuleItem]] = {}
    flat: list[MarketProductRuleItem] = []

    for code, items in raw_by_country.items():
        c_enum = Country(code)
        mapped: list[MarketProductRuleItem] = []
        for item in items:
            svc_key = str(item["service"])
            operator = str(item["operator"])
            rule_item = MarketProductRuleItem(
                country=c_enum,
                product_code=_product_code_for_service(svc_key, c_enum),
                service_key=svc_key,
                market_name=_market_display_name(svc_key, operator),
                operator=operator,
                min_bid_mw=float(item["min_bid_mw"]),
                min_bid_kw=float(item["min_bid_kw"]),
                symmetric_required=bool(item["symmetric_required"]),
                mtu_minutes=int(item["mtu_minutes"]),
                max_activation_time_s=float(item["max_activation_time_s"]),
                min_sustained_minutes=float(item["min_sustained_minutes"]),
                notes=str(item["notes"]),
            )
            mapped.append(rule_item)
            flat.append(rule_item)
        by_country[code] = mapped

    return MarketProductsResponse(
        country=country,
        products=flat,
        by_country=by_country,
    )


# ---------------------------------------------------------------------------
# Async DB-backed Application Service
# ---------------------------------------------------------------------------


def _asset_model_to_record(asset: Asset) -> AssetRecord:
    return AssetRecord(
        id=asset.id,
        name=asset.name,
        asset_type=asset.asset_type,
        capacity_kw=float(asset.capacity_kw),
        storage_kwh=float(asset.storage_kwh) if asset.storage_kwh is not None else None,
        efficiency=float(asset.efficiency) if asset.efficiency is not None else None,
        building_id=asset.building_id,
        metadata=dict(asset.metadata_) if isinstance(asset.metadata_, dict) else None,
    )


class FlexibilityService:
    """Database-backed service for Flexibility Region & Market Offers endpoints."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def _load_authorized_environment(
        self,
        environment_id: int,
        user_id: int,
    ) -> tuple[Environment, list[Building], list[Asset]]:
        environment = await environment_repo.get_environment(self._db, environment_id)
        if environment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )
        if environment.user_id != user_id:
            has_workspace_access = False
            if environment.workspace_id is not None:
                member = await workspace_repository.get_member(
                    self._db, environment.workspace_id, user_id
                )
                has_workspace_access = member is not None
            if not has_workspace_access:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Environment not found",
                )

        buildings = await building_repo.get_buildings(
            self._db, environment_id, skip=0, limit=1000
        )
        assets = await asset_repo.get_assets(
            self._db, environment_id, skip=0, limit=1000
        )
        return environment, buildings, assets

    async def compute_region(
        self,
        request: FlexibilityRegionRequest,
        user_id: int,
    ) -> FlexibilityRegionResponse:
        """Compute conservative Flexibility Region for an owned/accessible environment."""
        environment, buildings, assets = await self._load_authorized_environment(
            request.environment_id, user_id
        )
        env_ctx = EnvironmentContext(
            id=environment.id,
            name=environment.name,
            country=environment.country,
            building_count=len(buildings),
            weather_data=(
                dict(environment.weather_data)
                if isinstance(environment.weather_data, dict)
                else None
            ),
            metadata=(
                dict(environment.metadata_)
                if isinstance(environment.metadata_, dict)
                else None
            ),
        )
        records = [_asset_model_to_record(a) for a in assets]
        try:
            return compute_environment_flexibility_region(
                env=env_ctx,
                assets=records,
                horizon_steps=request.horizon_steps,
                dt_hours=request.dt_hours,
                confidence_level=request.confidence_level,
                forecast_sigma_kw=request.forecast_sigma_kw,
                grid_limit_kw=request.grid_limit_kw,
                country_override=request.country_override,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

    async def generate_market_offers(
        self,
        request: MarketOfferGenerationRequest,
        user_id: int,
    ) -> MarketOffersResponse:
        """Compute Flexibility Region and generate market-product flex offers."""
        environment, buildings, assets = await self._load_authorized_environment(
            request.environment_id, user_id
        )
        env_ctx = EnvironmentContext(
            id=environment.id,
            name=environment.name,
            country=environment.country,
            building_count=len(buildings),
            weather_data=(
                dict(environment.weather_data)
                if isinstance(environment.weather_data, dict)
                else None
            ),
            metadata=(
                dict(environment.metadata_)
                if isinstance(environment.metadata_, dict)
                else None
            ),
        )
        records = [_asset_model_to_record(a) for a in assets]
        try:
            return generate_environment_market_offers(
                env=env_ctx,
                assets=records,
                country_override=request.country,
                horizon_steps=request.horizon_steps,
                dt_hours=request.dt_hours,
                confidence_level=request.confidence_level,
                forecast_sigma_kw=request.forecast_sigma_kw,
                grid_limit_kw=request.grid_limit_kw,
                products=request.products,
                price_eur_mwh=request.price_eur_mwh,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc


def get_flexibility_service(
    db: AsyncSession = Depends(get_db),
) -> FlexibilityService:
    """FastAPI dependency returning a request-scoped ``FlexibilityService``."""
    return FlexibilityService(db)
