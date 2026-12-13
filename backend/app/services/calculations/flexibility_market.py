"""European 15-minute MTU flexibility market eligibility, Flexibility Region
aggregation, and BRP imbalance settlement engine.

Pure calculation module: zero database, ORM, FastAPI, or network imports.
All public functions follow strict dict-in / dict-out contracts with full
Python type annotations.

Primary standards & ADRs:
- ADR 0001 (Grid-Centric Flexibility Directionality):
  ``flex_up_kw >= 0`` increases net grid injection or decreases net grid
  withdrawal (BESS discharge, EV/HP/P2X/boiler load shedding, curtailed PV
  release, CHP ramp-up). ``flex_down_kw >= 0`` decreases net grid injection or
  increases net grid withdrawal (BESS charge, PV curtailment, EV/HP/P2X/boiler
  load increase, CHP ramp-down).
- ADR 0003 (Separating Gross Market Revenue from Avoided Cost Savings):
  ``market_revenue_eur`` (capacity + activation payments) is strictly separated
  from ``avoided_cost_eur`` (behind-the-meter retail electricity bill savings).
- ENTSO-E EBGL (Electricity Balancing Guideline) & SDAC 15-minute MTU:
  15-minute Market Time Unit (``dt_hours = timestep_minutes / 60.0``),
  technical pre-qualification rules for FCR, aFRR, mFRR, Day-Ahead, Intraday,
  and Congestion Management across NL (TenneT / GOPACS), SE (SvK), and BE
  (Elia), and BRP imbalance settlement.
- USEF & GOPACS Congestion Management:
  Hard site grid import/export limits, including net-congested zero-export
  constraints (e.g. Befo factory ``grid_export_limit_kw = 0.0``).

Sign convention for site net grid exchange:
- ``net_grid_kw > 0`` denotes net withdrawal (import) from the grid.
- ``net_grid_kw < 0`` denotes net injection (export) into the grid.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants & defaults
# ---------------------------------------------------------------------------

_DEFAULT_HORIZON_STEPS: int = 96  # 24 h at 15-min MTU
_DEFAULT_TIMESTEP_MINUTES: int = 15
_DEFAULT_CONFIDENCE_LEVEL: float = 0.90
_DEFAULT_CONSERVATIVE_RESERVE_MARGIN: float = 0.10
_DEFAULT_CONSERVATIVE_SIGMA_MULTIPLIER: float = 3.0

_DEFAULT_BESS_MIN_SOC: float = 0.10
_DEFAULT_BESS_MAX_SOC: float = 0.90
_DEFAULT_TES_MIN_SOC: float = 0.05
_DEFAULT_TES_MAX_SOC: float = 0.95
_DEFAULT_STORAGE_EFFICIENCY: float = 0.95
_DEFAULT_CHP_MIN_MODULATION: float = 0.30

_ASSET_TYPE_ALIASES: dict[str, str] = {
    "BESS": "BESS",
    "BATTERY": "BESS",
    "SOLAR_PV": "SOLAR_PV",
    "PV": "SOLAR_PV",
    "EV_CHARGER": "EV_CHARGER",
    "EV": "EV_CHARGER",
    "HEAT_PUMP": "HEAT_PUMP",
    "HP": "HEAT_PUMP",
    "THERMAL_STORAGE": "THERMAL_STORAGE",
    "TES": "THERMAL_STORAGE",
    "CHP": "CHP",
    "BOILER": "BOILER",
    "P2X": "P2X",
    "ELECTROLYZER": "P2X",
}

_DEFAULT_RESPONSE_TIME_S: dict[str, float] = {
    "BESS": 2.0,
    "SOLAR_PV": 5.0,
    "EV_CHARGER": 10.0,
    "P2X": 15.0,
    "HEAT_PUMP": 60.0,
    "THERMAL_STORAGE": 60.0,
    "BOILER": 120.0,
    "CHP": 300.0,
}

_SERVICE_ORDER: tuple[str, ...] = (
    "FCR",
    "aFRR",
    "mFRR",
    "DAY_AHEAD",
    "INTRADAY",
    "CONGESTION_MANAGEMENT",
)

_SUPPORTED_SETTLEMENT_MODES: frozenset[str] = frozenset(
    {"signed_ebgl", "symmetric_penalty"}
)

_STANDARD_NORMAL = NormalDist(mu=0.0, sigma=1.0)


@dataclass(frozen=True)
class _MarketRule:
    """Static technical pre-qualification criteria for one European market."""

    service: str
    operator: str
    min_bid_kw: float
    symmetric_required: bool
    max_activation_time_s: float
    min_sustained_minutes: float
    notes: str = ""


_MARKET_RULES: dict[str, dict[str, _MarketRule]] = {
    "NL": {
        "FCR": _MarketRule(
            service="FCR",
            operator="TenneT",
            min_bid_kw=100.0,
            symmetric_required=True,
            max_activation_time_s=30.0,
            min_sustained_minutes=15.0,
            notes="Continental Europe FCR Cooperation: strictly symmetric upward/downward bid, 30 s FAT, 15 min LER endurance.",
        ),
        "aFRR": _MarketRule(
            service="aFRR",
            operator="TenneT",
            min_bid_kw=1000.0,
            symmetric_required=False,
            max_activation_time_s=300.0,
            min_sustained_minutes=15.0,
            notes="ENTSO-E PICASSO / TenneT aFRR: asymmetric 15-min MTU bids, 5 min full activation time.",
        ),
        "mFRR": _MarketRule(
            service="mFRR",
            operator="TenneT",
            min_bid_kw=1000.0,
            symmetric_required=False,
            max_activation_time_s=750.0,
            min_sustained_minutes=15.0,
            notes="ENTSO-E MARI / TenneT mFRR: asymmetric 15-min MTU bids, 12.5 min full activation time.",
        ),
        "DAY_AHEAD": _MarketRule(
            service="DAY_AHEAD",
            operator="EPEX SPOT",
            min_bid_kw=100.0,
            symmetric_required=False,
            max_activation_time_s=900.0,
            min_sustained_minutes=15.0,
            notes="SDAC 15-min MTU wholesale day-ahead energy market (0.1 MW minimum bid).",
        ),
        "INTRADAY": _MarketRule(
            service="INTRADAY",
            operator="EPEX SPOT",
            min_bid_kw=100.0,
            symmetric_required=False,
            max_activation_time_s=900.0,
            min_sustained_minutes=15.0,
            notes="SIDC continuous intraday 15-min MTU energy market (0.1 MW minimum bid).",
        ),
        "CONGESTION_MANAGEMENT": _MarketRule(
            service="CONGESTION_MANAGEMENT",
            operator="GOPACS",
            min_bid_kw=50.0,
            symmetric_required=False,
            max_activation_time_s=900.0,
            min_sustained_minutes=60.0,
            notes="USEF / GOPACS Dutch DSO-TSO congestion platform (0.05 MW minimum bid, 1 h sustained block).",
        ),
    },
    "SE": {
        "FCR": _MarketRule(
            service="FCR",
            operator="SvK",
            min_bid_kw=100.0,
            symmetric_required=False,
            max_activation_time_s=30.0,
            min_sustained_minutes=20.0,
            notes=(
                "SvK procures asymmetric FCR-D Up/Down (0.1 MW, 20 min LER endurance) "
                "and symmetric FCR-N (0.1 MW, 1 h endurance); static check uses asymmetric FCR-D."
            ),
        ),
        "aFRR": _MarketRule(
            service="aFRR",
            operator="SvK",
            min_bid_kw=1000.0,
            symmetric_required=False,
            max_activation_time_s=300.0,
            min_sustained_minutes=15.0,
            notes="Nordic aFRR / PICASSO: asymmetric 15-min MTU bids, 5 min full activation time.",
        ),
        "mFRR": _MarketRule(
            service="mFRR",
            operator="SvK",
            min_bid_kw=5000.0,
            symmetric_required=False,
            max_activation_time_s=750.0,
            min_sustained_minutes=15.0,
            notes="SvK Nordic mFRR energy activation market (5 MW threshold, 12.5 min FAT, 15-min MTU).",
        ),
        "DAY_AHEAD": _MarketRule(
            service="DAY_AHEAD",
            operator="Nord Pool",
            min_bid_kw=100.0,
            symmetric_required=False,
            max_activation_time_s=900.0,
            min_sustained_minutes=15.0,
            notes="Nord Pool / SDAC 15-min MTU day-ahead market (0.1 MW minimum bid).",
        ),
        "INTRADAY": _MarketRule(
            service="INTRADAY",
            operator="Nord Pool",
            min_bid_kw=100.0,
            symmetric_required=False,
            max_activation_time_s=900.0,
            min_sustained_minutes=15.0,
            notes="Nord Pool / SIDC continuous intraday 15-min MTU market (0.1 MW minimum bid).",
        ),
        "CONGESTION_MANAGEMENT": _MarketRule(
            service="CONGESTION_MANAGEMENT",
            operator="Local DSO (SE)",
            min_bid_kw=100.0,
            symmetric_required=False,
            max_activation_time_s=900.0,
            min_sustained_minutes=60.0,
            notes="Swedish local DSO flexibility markets (e.g. Effekthandel Väst / Sthlmflex; 0.1 MW, 1 h block).",
        ),
    },
    "BE": {
        "FCR": _MarketRule(
            service="FCR",
            operator="Elia",
            min_bid_kw=1000.0,
            symmetric_required=True,
            max_activation_time_s=30.0,
            min_sustained_minutes=15.0,
            notes="Elia / FCR Cooperation: strictly symmetric 1 MW minimum bid, 30 s FAT, 15 min LER endurance.",
        ),
        "aFRR": _MarketRule(
            service="aFRR",
            operator="Elia",
            min_bid_kw=1000.0,
            symmetric_required=False,
            max_activation_time_s=300.0,
            min_sustained_minutes=15.0,
            notes="Elia / PICASSO aFRR: asymmetric 1 MW minimum bid, 5 min full activation time, 15-min MTU.",
        ),
        "mFRR": _MarketRule(
            service="mFRR",
            operator="Elia",
            min_bid_kw=1000.0,
            symmetric_required=False,
            max_activation_time_s=750.0,
            min_sustained_minutes=15.0,
            notes="Elia / MARI mFRR: asymmetric 1 MW minimum bid, 12.5 min full activation time, 15-min MTU.",
        ),
        "DAY_AHEAD": _MarketRule(
            service="DAY_AHEAD",
            operator="EPEX SPOT Belgium",
            min_bid_kw=100.0,
            symmetric_required=False,
            max_activation_time_s=900.0,
            min_sustained_minutes=15.0,
            notes="EPEX SPOT Belgium / SDAC 15-min MTU day-ahead market (0.1 MW minimum bid).",
        ),
        "INTRADAY": _MarketRule(
            service="INTRADAY",
            operator="EPEX SPOT Belgium",
            min_bid_kw=100.0,
            symmetric_required=False,
            max_activation_time_s=900.0,
            min_sustained_minutes=15.0,
            notes="EPEX SPOT Belgium / SIDC continuous intraday 15-min MTU market (0.1 MW minimum bid).",
        ),
        "CONGESTION_MANAGEMENT": _MarketRule(
            service="CONGESTION_MANAGEMENT",
            operator="Elia / DSO (BE)",
            min_bid_kw=100.0,
            symmetric_required=False,
            max_activation_time_s=900.0,
            min_sustained_minutes=60.0,
            notes="Belgian TSO/DSO local congestion management (0.1 MW minimum bid, 1 h sustained block).",
        ),
    },
}


def get_market_rules(country: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """Return European 15-minute MTU market pre-qualification rules per country.

    Args:
        country: Optional ISO-3166 alpha-2 country code (``"NL"``, ``"SE"``, or
            ``"BE"``). When omitted, returns rules for all supported countries.

    Returns:
        Dict mapping country code to an ordered list of rule dicts.
    """
    selected_countries: tuple[str, ...]
    if country is not None:
        if not isinstance(country, str) or not country.strip():
            raise ValueError("country must be a non-empty string (NL, SE, or BE)")
        code = country.strip().upper()
        if code not in _MARKET_RULES:
            supported = ", ".join(sorted(_MARKET_RULES))
            raise ValueError(
                f"Unsupported country '{country}'. Supported countries: {supported}"
            )
        selected_countries = (code,)
    else:
        selected_countries = tuple(sorted(_MARKET_RULES))

    result: dict[str, list[dict[str, Any]]] = {}
    for code in selected_countries:
        rules = _MARKET_RULES[code]
        result[code] = [
            {
                "country": code,
                "service": rules[svc].service,
                "operator": rules[svc].operator,
                "min_bid_kw": rules[svc].min_bid_kw,
                "min_bid_mw": round(rules[svc].min_bid_kw / 1000.0, 4),
                "symmetric_required": rules[svc].symmetric_required,
                "mtu_minutes": _DEFAULT_TIMESTEP_MINUTES,
                "max_activation_time_s": rules[svc].max_activation_time_s,
                "min_sustained_minutes": rules[svc].min_sustained_minutes,
                "notes": rules[svc].notes,
            }
            for svc in _SERVICE_ORDER
        ]
    return result


# ---------------------------------------------------------------------------
# Validation & coercion helpers
# ---------------------------------------------------------------------------


def _require_finite_float(value: Any, name: str) -> float:
    """Validate and convert a scalar numeric value to a finite float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _require_non_negative_float(value: Any, name: str) -> float:
    """Validate a finite float >= 0."""
    result = _require_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0, got {result}")
    return result


def _require_positive_float(value: Any, name: str) -> float:
    """Validate a finite float > 0."""
    result = _require_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} must be > 0, got {result}")
    return result


def _require_fraction(value: Any, name: str) -> float:
    """Validate a finite float in [0.0, 1.0]."""
    result = _require_finite_float(value, name)
    if result < 0.0 or result > 1.0:
        raise ValueError(f"{name} must be within [0.0, 1.0], got {result}")
    return result


def _require_series(
    value: Any,
    name: str,
    *,
    non_negative: bool = False,
) -> list[float]:
    """Validate a sequence of finite floats."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    out: list[float] = []
    for idx, item in enumerate(value):
        num = (
            _require_non_negative_float(item, f"{name}[{idx}]")
            if non_negative
            else _require_finite_float(item, f"{name}[{idx}]")
        )
        out.append(num)
    return out


def _expand_series(
    value: Any,
    length: int,
    name: str,
    *,
    default: float = 0.0,
    non_negative: bool = False,
    fraction: bool = False,
) -> list[float]:
    """Expand a scalar or sequence to a validated list of length ``length``."""
    if value is None:
        return [default] * length
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if fraction:
            scalar = _require_fraction(value, name)
        elif non_negative:
            scalar = _require_non_negative_float(value, name)
        else:
            scalar = _require_finite_float(value, name)
        return [scalar] * length
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a finite number or sequence of numbers")
    if len(value) != length:
        raise ValueError(f"{name} length ({len(value)}) must match horizon ({length})")
    out: list[float] = []
    for idx, item in enumerate(value):
        if fraction:
            out.append(_require_fraction(item, f"{name}[{idx}]"))
        elif non_negative:
            out.append(_require_non_negative_float(item, f"{name}[{idx}]"))
        else:
            out.append(_require_finite_float(item, f"{name}[{idx}]"))
    return out


def _round4(value: float) -> float:
    return round(value, 4)


def _round_series(values: Sequence[float]) -> list[float]:
    return [round(v, 4) for v in values]


def _normalize_asset_type(raw_type: Any, asset_id: str) -> str:
    if not isinstance(raw_type, str) or not raw_type.strip():
        raise ValueError(f"Asset '{asset_id}' must specify a non-empty asset_type")
    key = raw_type.strip().upper()
    canonical = _ASSET_TYPE_ALIASES.get(key)
    if canonical is None:
        supported = ", ".join(sorted(set(_ASSET_TYPE_ALIASES.values())))
        raise ValueError(
            f"Asset '{asset_id}' has unsupported asset_type '{raw_type}'. "
            f"Supported: {supported}"
        )
    return canonical


# ---------------------------------------------------------------------------
# Per-asset flexibility physics (ADR 0001 grid-centric directionality)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _AssetFlexProfile:
    """Internal per-asset flexibility and energy endurance series."""

    flex_up_kw: list[float]
    flex_down_kw: list[float]
    energy_up_kwh_series: list[float] | None = None
    energy_down_kwh_series: list[float] | None = None
    baseline_curtailment_up_kw: list[float] | None = None
    baseline_curtailment_down_kw: list[float] | None = None


def _compute_storage_flex(
    *,
    asset: Mapping[str, Any],
    asset_id: str,
    asset_type: str,
    horizon_steps: int,
    dt_hours: float,
    availability: list[float],
) -> _AssetFlexProfile:
    """Compute per-interval grid-centric flex_up / flex_down and energy series for BESS or TES."""
    capacity_raw = asset.get(
        "capacity_kw",
        asset.get("rated_power_kw", asset.get("power_kw", 0.0)),
    )
    rated_kw = _require_non_negative_float(capacity_raw, f"{asset_id}.capacity_kw")
    max_discharge_kw = _require_non_negative_float(
        asset.get("max_discharge_kw", rated_kw),
        f"{asset_id}.max_discharge_kw",
    )
    max_charge_kw = _require_non_negative_float(
        asset.get("max_charge_kw", rated_kw),
        f"{asset_id}.max_charge_kw",
    )

    energy_cap_raw = asset.get("energy_capacity_kwh", asset.get("capacity_kwh"))
    energy_cap_kwh: float | None = (
        _require_non_negative_float(energy_cap_raw, f"{asset_id}.energy_capacity_kwh")
        if energy_cap_raw is not None
        else None
    )

    default_min_soc = (
        _DEFAULT_BESS_MIN_SOC if asset_type == "BESS" else _DEFAULT_TES_MIN_SOC
    )
    default_max_soc = (
        _DEFAULT_BESS_MAX_SOC if asset_type == "BESS" else _DEFAULT_TES_MAX_SOC
    )
    min_soc = _require_fraction(
        asset.get("min_soc", default_min_soc),
        f"{asset_id}.min_soc",
    )
    max_soc = _require_fraction(
        asset.get("max_soc", default_max_soc),
        f"{asset_id}.max_soc",
    )
    if min_soc > max_soc:
        raise ValueError(
            f"{asset_id}.min_soc ({min_soc}) must be <= max_soc ({max_soc})"
        )

    if "round_trip_efficiency" in asset and asset["round_trip_efficiency"] is not None:
        rte = _require_positive_float(
            asset["round_trip_efficiency"],
            f"{asset_id}.round_trip_efficiency",
        )
        if rte > 1.0:
            raise ValueError(f"{asset_id}.round_trip_efficiency must be <= 1.0")
        default_eff = math.sqrt(rte)
    else:
        default_eff = _DEFAULT_STORAGE_EFFICIENCY

    charge_eff = _require_positive_float(
        asset.get("charge_efficiency", asset.get("efficiency", default_eff)),
        f"{asset_id}.charge_efficiency",
    )
    discharge_eff = _require_positive_float(
        asset.get("discharge_efficiency", asset.get("efficiency", default_eff)),
        f"{asset_id}.discharge_efficiency",
    )
    if charge_eff > 1.0 or discharge_eff > 1.0:
        raise ValueError(f"{asset_id} charge/discharge efficiencies must be <= 1.0")

    cop = (
        _require_positive_float(asset.get("cop", 1.0), f"{asset_id}.cop")
        if asset_type == "THERMAL_STORAGE"
        else 1.0
    )

    # Baseline net electrical injection (>0 discharging/reducing load, <0 charging)
    if "baseline_discharge_kw" in asset or "baseline_charge_kw" in asset:
        base_dis = _expand_series(
            asset.get("baseline_discharge_kw", 0.0),
            horizon_steps,
            f"{asset_id}.baseline_discharge_kw",
            non_negative=True,
        )
        base_chg = _expand_series(
            asset.get("baseline_charge_kw", 0.0),
            horizon_steps,
            f"{asset_id}.baseline_charge_kw",
            non_negative=True,
        )
        baseline_inj = [d - c for d, c in zip(base_dis, base_chg, strict=True)]
    else:
        baseline_inj = _expand_series(
            asset.get("baseline_power_kw", 0.0),
            horizon_steps,
            f"{asset_id}.baseline_power_kw",
            default=0.0,
        )

    # SoC trajectory: either explicit per-step list or propagated from scalar initial SoC
    raw_soc = asset.get("soc", asset.get("initial_soc", 0.5))
    if isinstance(raw_soc, Sequence) and not isinstance(raw_soc, (str, bytes)):
        soc_series = _expand_series(
            raw_soc,
            horizon_steps,
            f"{asset_id}.soc",
            fraction=True,
        )
    else:
        soc_val = _require_fraction(raw_soc, f"{asset_id}.soc")
        soc_series = []
        current_soc = soc_val
        for t in range(horizon_steps):
            soc_series.append(current_soc)
            if energy_cap_kwh is not None and energy_cap_kwh > 0.0:
                p_inj = baseline_inj[t]
                if p_inj > 0.0:
                    delta_kwh = (p_inj * cop * dt_hours) / discharge_eff
                    current_soc = max(0.0, current_soc - delta_kwh / energy_cap_kwh)
                elif p_inj < 0.0:
                    delta_kwh = (-p_inj * cop * charge_eff) * dt_hours
                    current_soc = min(1.0, current_soc + delta_kwh / energy_cap_kwh)

    flex_up: list[float] = []
    flex_down: list[float] = []
    energy_up_list: list[float] = []
    energy_down_list: list[float] = []
    curtail_up_list: list[float] = []
    curtail_down_list: list[float] = []

    for t in range(horizon_steps):
        soc_t = soc_series[t]
        base_t = baseline_inj[t]
        avail_t = availability[t]

        if energy_cap_kwh is not None:
            usable_dis_kwh = (
                max(0.0, soc_t - min_soc) * energy_cap_kwh * discharge_eff / cop
            )
            usable_chg_kwh = (
                max(0.0, max_soc - soc_t) * energy_cap_kwh / (charge_eff * cop)
            )
            energy_up_list.append(usable_dis_kwh * avail_t)
            energy_down_list.append(usable_chg_kwh * avail_t)
            # Stopping baseline charging (base_t < 0) yields upward flex with zero
            # stored energy draw; stopping baseline discharging (base_t > 0) yields
            # downward flex with zero charging headroom needed.
            curtail_up_list.append(max(0.0, -base_t) * avail_t)
            curtail_down_list.append(max(0.0, base_t) * avail_t)
            p_max_inj = min(max_discharge_kw, usable_dis_kwh / dt_hours)
            p_max_abs = min(max_charge_kw, usable_chg_kwh / dt_hours)
        else:
            p_max_inj = max_discharge_kw
            p_max_abs = max_charge_kw

        # ADR 0001:
        # flex_up increases net injection from base_t up to +p_max_inj
        # flex_down decreases net injection from base_t down to -p_max_abs
        up_t = max(0.0, p_max_inj - base_t) * avail_t
        down_t = max(0.0, base_t + p_max_abs) * avail_t
        flex_up.append(up_t)
        flex_down.append(down_t)

    has_energy = energy_cap_kwh is not None
    return _AssetFlexProfile(
        flex_up_kw=flex_up,
        flex_down_kw=flex_down,
        energy_up_kwh_series=energy_up_list if has_energy else None,
        energy_down_kwh_series=energy_down_list if has_energy else None,
        baseline_curtailment_up_kw=curtail_up_list if has_energy else None,
        baseline_curtailment_down_kw=curtail_down_list if has_energy else None,
    )


def _compute_solar_pv_flex(
    *,
    asset: Mapping[str, Any],
    asset_id: str,
    horizon_steps: int,
    availability: list[float],
) -> tuple[list[float], list[float]]:
    """Compute per-interval grid-centric flex_up / flex_down for Solar PV.

    ADR 0001:
    - ``flex_up``: releasing active curtailment (available_power_kw > baseline_power_kw).
    - ``flex_down``: curtailing generation below baseline_power_kw down to min_power_kw.
    """
    baseline_gen = _expand_series(
        asset.get("baseline_power_kw", 0.0),
        horizon_steps,
        f"{asset_id}.baseline_power_kw",
        default=0.0,
        non_negative=True,
    )
    if "available_power_kw" in asset and asset["available_power_kw"] is not None:
        available_gen = _expand_series(
            asset["available_power_kw"],
            horizon_steps,
            f"{asset_id}.available_power_kw",
            non_negative=True,
        )
    else:
        available_gen = list(baseline_gen)

    min_power = _expand_series(
        asset.get("min_power_kw", 0.0),
        horizon_steps,
        f"{asset_id}.min_power_kw",
        default=0.0,
        non_negative=True,
    )

    flex_up: list[float] = []
    flex_down: list[float] = []
    for t in range(horizon_steps):
        avail_t = availability[t]
        # Curtailment release increases net injection -> flex_up
        up_t = max(0.0, available_gen[t] - baseline_gen[t]) * avail_t
        # Active curtailment decreases net injection -> flex_down
        down_t = max(0.0, baseline_gen[t] - min_power[t]) * avail_t
        flex_up.append(up_t)
        flex_down.append(down_t)
    return flex_up, flex_down


def _compute_chp_flex(
    *,
    asset: Mapping[str, Any],
    asset_id: str,
    horizon_steps: int,
    availability: list[float],
) -> tuple[list[float], list[float]]:
    """Compute per-interval grid-centric flex_up / flex_down for CHP.

    ADR 0001:
    - ``flex_up``: ramp electrical output upward toward rated capacity.
    - ``flex_down``: modulate electrical output downward to minimum technical load.
    """
    capacity_kw = _require_non_negative_float(
        asset.get(
            "capacity_kw", asset.get("rated_power_kw", asset.get("power_kw", 0.0))
        ),
        f"{asset_id}.capacity_kw",
    )
    baseline_gen = _expand_series(
        asset.get("baseline_power_kw", 0.0),
        horizon_steps,
        f"{asset_id}.baseline_power_kw",
        default=0.0,
        non_negative=True,
    )
    min_mod_frac = _require_fraction(
        asset.get("min_modulation_fraction", _DEFAULT_CHP_MIN_MODULATION),
        f"{asset_id}.min_modulation_fraction",
    )
    explicit_min = asset.get("min_power_kw")
    min_power_series = (
        _expand_series(
            explicit_min,
            horizon_steps,
            f"{asset_id}.min_power_kw",
            non_negative=True,
        )
        if explicit_min is not None
        else None
    )
    must_run = bool(asset.get("must_run", False))

    flex_up: list[float] = []
    flex_down: list[float] = []
    for t in range(horizon_steps):
        avail_t = availability[t]
        base_t = baseline_gen[t]
        max_t = max(capacity_kw, base_t)
        if min_power_series is not None:
            min_t = min_power_series[t]
        elif base_t > 0.0 or must_run:
            min_t = capacity_kw * min_mod_frac
        else:
            min_t = 0.0
        up_t = max(0.0, max_t - base_t) * avail_t
        down_t = max(0.0, base_t - min_t) * avail_t
        flex_up.append(up_t)
        flex_down.append(down_t)
    return flex_up, flex_down


def _compute_controllable_load_flex(
    *,
    asset: Mapping[str, Any],
    asset_id: str,
    asset_type: str,
    horizon_steps: int,
    dt_hours: float,
    availability: list[float],
) -> _AssetFlexProfile:
    """Compute per-interval grid-centric flex_up / flex_down for controllable loads
    (EV_CHARGER, HEAT_PUMP, BOILER, P2X).

    ADR 0001:
    - ``flex_up``: shedding / throttling load reduces net grid withdrawal
      (plus optional V2G discharge for EV_CHARGER).
    - ``flex_down``: increasing / pre-heating / accelerating load increases net
      grid withdrawal up to rated capacity.
    """
    capacity_kw = _require_non_negative_float(
        asset.get(
            "capacity_kw", asset.get("rated_power_kw", asset.get("power_kw", 0.0))
        ),
        f"{asset_id}.capacity_kw",
    )
    baseline_load = _expand_series(
        asset.get("baseline_power_kw", 0.0),
        horizon_steps,
        f"{asset_id}.baseline_power_kw",
        default=0.0,
        non_negative=True,
    )
    min_mod_frac = _require_fraction(
        asset.get("min_modulation_fraction", 0.0),
        f"{asset_id}.min_modulation_fraction",
    )
    if "min_power_kw" in asset and asset["min_power_kw"] is not None:
        min_load = _expand_series(
            asset["min_power_kw"],
            horizon_steps,
            f"{asset_id}.min_power_kw",
            non_negative=True,
        )
    else:
        min_load = [capacity_kw * min_mod_frac] * horizon_steps

    if "max_power_kw" in asset and asset["max_power_kw"] is not None:
        max_load = _expand_series(
            asset["max_power_kw"],
            horizon_steps,
            f"{asset_id}.max_power_kw",
            non_negative=True,
        )
    else:
        max_load = [max(capacity_kw, b) for b in baseline_load]

    # Optional V2G discharge capability for EV_CHARGER
    v2g_enabled = asset_type == "EV_CHARGER" and bool(asset.get("v2g_enabled", False))
    v2g_power_kw = (
        _require_non_negative_float(
            asset.get("v2g_power_kw", capacity_kw),
            f"{asset_id}.v2g_power_kw",
        )
        if v2g_enabled
        else 0.0
    )

    # Optional energy buffer (e.g. EV battery SoC or thermal comfort buffer kWh)
    energy_cap_raw = asset.get(
        "energy_capacity_kwh",
        asset.get("thermal_energy_capacity_kwh"),
    )
    energy_cap_kwh: float | None = (
        _require_non_negative_float(energy_cap_raw, f"{asset_id}.energy_capacity_kwh")
        if energy_cap_raw is not None
        else None
    )
    soc_series: list[float] | None = None
    min_soc = 0.0
    max_soc = 1.0
    if energy_cap_kwh is not None:
        min_soc = _require_fraction(asset.get("min_soc", 0.2), f"{asset_id}.min_soc")
        max_soc = _require_fraction(asset.get("max_soc", 0.9), f"{asset_id}.max_soc")
        if min_soc > max_soc:
            raise ValueError(
                f"{asset_id}.min_soc ({min_soc}) must be <= max_soc ({max_soc})"
            )
        soc_series = _expand_series(
            asset.get("soc", asset.get("initial_soc", 0.5)),
            horizon_steps,
            f"{asset_id}.soc",
            fraction=True,
        )

    flex_up: list[float] = []
    flex_down: list[float] = []
    energy_up_list: list[float] = []
    energy_down_list: list[float] = []
    curtail_up_list: list[float] = []
    curtail_down_list: list[float] = []

    for t in range(horizon_steps):
        avail_t = availability[t]
        base_t = baseline_load[t]
        # Load shedding decreases grid withdrawal -> flex_up
        shed_kw = max(0.0, base_t - min_load[t])
        v2g_kw = v2g_power_kw
        if v2g_enabled and energy_cap_kwh is not None and soc_series is not None:
            usable_v2g_kwh = max(0.0, soc_series[t] - min_soc) * energy_cap_kwh
            v2g_kw = min(v2g_kw, usable_v2g_kwh / dt_hours)

        # Load ramp-up increases grid withdrawal -> flex_down
        ramp_up_load_kw = max(0.0, max_load[t] - base_t)

        if energy_cap_kwh is not None and soc_series is not None:
            e_up_kwh = max(0.0, soc_series[t] - min_soc) * energy_cap_kwh
            e_down_kwh = max(0.0, max_soc - soc_series[t]) * energy_cap_kwh
            energy_up_list.append(e_up_kwh * avail_t)
            energy_down_list.append(e_down_kwh * avail_t)
            if v2g_enabled:
                # Stopping EV charging (shed_kw) needs zero stored energy;
                # only V2G discharge draws from stored battery energy.
                curtail_up_list.append(shed_kw * avail_t)
            else:
                shed_kw = min(shed_kw, e_up_kwh / dt_hours)
                curtail_up_list.append(0.0)
            curtail_down_list.append(0.0)
            ramp_up_load_kw = min(ramp_up_load_kw, e_down_kwh / dt_hours)

        flex_up.append((shed_kw + v2g_kw) * avail_t)
        flex_down.append(ramp_up_load_kw * avail_t)

    has_energy = energy_cap_kwh is not None and soc_series is not None
    return _AssetFlexProfile(
        flex_up_kw=flex_up,
        flex_down_kw=flex_down,
        energy_up_kwh_series=energy_up_list if has_energy else None,
        energy_down_kwh_series=energy_down_list if has_energy else None,
        baseline_curtailment_up_kw=curtail_up_list if has_energy else None,
        baseline_curtailment_down_kw=curtail_down_list if has_energy else None,
    )


# ---------------------------------------------------------------------------
# Public API 1: Flexibility Region aggregation
# ---------------------------------------------------------------------------


def compute_flexibility_region(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute nominal, stochastic, and conservative Flexibility Regions.

    Aggregates device-level flexibility across multi-energy assets under
    ADR 0001 grid-centric directionality, enforcing per-asset SoC / modulation
    constraints and hard site grid import/export limits (including zero-export
    constraints such as ``grid_export_limit_kw = 0.0``).

    Guarantees the pointwise monotonicity invariant at every interval ``t``:
        ``0.0 <= conservative_flex_*[t] <= stochastic_flex_*[t] <= nominal_flex_*[t]``

    Args:
        payload: Dict with keys:
            - ``assets``: list of asset dicts (BESS/BATTERY, SOLAR_PV,
              EV_CHARGER, HEAT_PUMP, THERMAL_STORAGE, CHP, BOILER, P2X).
            - ``horizon_steps``: int >= 0 (default 96 for 24 h at 15-min MTU).
            - ``timestep_minutes``: float > 0 (default 15).
            - ``grid_import_limit_kw``: optional float >= 0 (max site net import kW).
            - ``grid_export_limit_kw``: optional float >= 0 (max site net export kW;
              ``0.0`` enforces a hard zero-export limit).
            - ``baseline_net_grid_kw``: optional float or sequence[float] (site net
              grid power kW; >0 import, <0 export; default 0.0).
            - ``uncertainty_std_kw``: optional float or sequence[float] >= 0 (kW).
            - ``confidence_level``: float in [0.5, 1.0) (default 0.90).
            - ``worst_case_margin_kw``: optional float or sequence[float] >= 0 (kW).
            - ``reserve_margin_fraction``: optional float in [0.0, 1.0] (default 0.10,
              used when ``worst_case_margin_kw`` is not explicitly provided).

    Returns:
        Dict containing per-interval nominal, stochastic, and conservative
        ``flex_up_kw`` / ``flex_down_kw`` series, per-asset breakdowns,
        grid-clipping diagnostics, and summary KPIs.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping/dict")

    raw_horizon = payload.get("horizon_steps", _DEFAULT_HORIZON_STEPS)
    if isinstance(raw_horizon, bool) or not isinstance(raw_horizon, int):
        raise ValueError("horizon_steps must be an integer >= 0")
    if raw_horizon < 0:
        raise ValueError(f"horizon_steps must be >= 0, got {raw_horizon}")
    horizon_steps = raw_horizon

    timestep_minutes = _require_positive_float(
        payload.get("timestep_minutes", _DEFAULT_TIMESTEP_MINUTES),
        "timestep_minutes",
    )
    dt_hours = timestep_minutes / 60.0

    confidence_level = _require_finite_float(
        payload.get("confidence_level", _DEFAULT_CONFIDENCE_LEVEL),
        "confidence_level",
    )
    if confidence_level < 0.5 or confidence_level >= 1.0:
        raise ValueError(
            f"confidence_level must be in [0.5, 1.0), got {confidence_level}"
        )
    z_score = _STANDARD_NORMAL.inv_cdf(confidence_level)

    grid_import_limit_raw = payload.get("grid_import_limit_kw")
    grid_import_limit_kw: float | None = (
        _require_non_negative_float(grid_import_limit_raw, "grid_import_limit_kw")
        if grid_import_limit_raw is not None
        else None
    )

    grid_export_limit_raw = payload.get("grid_export_limit_kw")
    grid_export_limit_kw: float | None = (
        _require_non_negative_float(grid_export_limit_raw, "grid_export_limit_kw")
        if grid_export_limit_raw is not None
        else None
    )

    baseline_net_grid = _expand_series(
        payload.get("baseline_net_grid_kw", 0.0),
        horizon_steps,
        "baseline_net_grid_kw",
        default=0.0,
    )

    portfolio_std = _expand_series(
        payload.get("uncertainty_std_kw", 0.0),
        horizon_steps,
        "uncertainty_std_kw",
        default=0.0,
        non_negative=True,
    )

    worst_case_raw = payload.get("worst_case_margin_kw")
    worst_case_margin: list[float] | None = (
        _expand_series(
            worst_case_raw,
            horizon_steps,
            "worst_case_margin_kw",
            non_negative=True,
        )
        if worst_case_raw is not None
        else None
    )

    reserve_margin_fraction = _require_fraction(
        payload.get("reserve_margin_fraction", _DEFAULT_CONSERVATIVE_RESERVE_MARGIN),
        "reserve_margin_fraction",
    )

    raw_assets = payload.get("assets", [])
    if isinstance(raw_assets, (str, bytes)) or not isinstance(raw_assets, Sequence):
        raise ValueError("assets must be a sequence of asset dicts")

    raw_flex_up = [0.0] * horizon_steps
    raw_flex_down = [0.0] * horizon_steps
    asset_var_sq = [0.0] * horizon_steps
    per_asset_results: list[dict[str, Any]] = []
    response_times: list[float] = []

    for idx, asset in enumerate(raw_assets):
        if not isinstance(asset, Mapping):
            raise ValueError(f"assets[{idx}] must be a mapping/dict")
        asset_id = str(
            asset.get("asset_id", asset.get("id", asset.get("name", f"asset_{idx}")))
        )
        asset_type = _normalize_asset_type(
            asset.get("asset_type", asset.get("type")),
            asset_id,
        )
        availability = _expand_series(
            asset.get("availability", asset.get("availability_factor", 1.0)),
            horizon_steps,
            f"{asset_id}.availability",
            default=1.0,
            fraction=True,
        )
        response_time_s = _require_non_negative_float(
            asset.get("response_time_s", _DEFAULT_RESPONSE_TIME_S[asset_type]),
            f"{asset_id}.response_time_s",
        )
        asset_std = _expand_series(
            asset.get("uncertainty_std_kw", 0.0),
            horizon_steps,
            f"{asset_id}.uncertainty_std_kw",
            default=0.0,
            non_negative=True,
        )

        energy_up_series: list[float] | None = None
        energy_down_series: list[float] | None = None
        curtail_up_series: list[float] | None = None
        curtail_down_series: list[float] | None = None

        if asset_type in ("BESS", "THERMAL_STORAGE"):
            profile = _compute_storage_flex(
                asset=asset,
                asset_id=asset_id,
                asset_type=asset_type,
                horizon_steps=horizon_steps,
                dt_hours=dt_hours,
                availability=availability,
            )
            a_up = profile.flex_up_kw
            a_down = profile.flex_down_kw
            energy_up_series = profile.energy_up_kwh_series
            energy_down_series = profile.energy_down_kwh_series
            curtail_up_series = profile.baseline_curtailment_up_kw
            curtail_down_series = profile.baseline_curtailment_down_kw
        elif asset_type == "SOLAR_PV":
            a_up, a_down = _compute_solar_pv_flex(
                asset=asset,
                asset_id=asset_id,
                horizon_steps=horizon_steps,
                availability=availability,
            )
        elif asset_type == "CHP":
            a_up, a_down = _compute_chp_flex(
                asset=asset,
                asset_id=asset_id,
                horizon_steps=horizon_steps,
                availability=availability,
            )
        else:
            profile = _compute_controllable_load_flex(
                asset=asset,
                asset_id=asset_id,
                asset_type=asset_type,
                horizon_steps=horizon_steps,
                dt_hours=dt_hours,
                availability=availability,
            )
            a_up = profile.flex_up_kw
            a_down = profile.flex_down_kw
            energy_up_series = profile.energy_up_kwh_series
            energy_down_series = profile.energy_down_kwh_series
            curtail_up_series = profile.baseline_curtailment_up_kw
            curtail_down_series = profile.baseline_curtailment_down_kw

        energy_up_kwh: float | None = (
            min(energy_up_series) if energy_up_series else None
        )
        energy_down_kwh: float | None = (
            min(energy_down_series) if energy_down_series else None
        )

        for t in range(horizon_steps):
            raw_flex_up[t] += a_up[t]
            raw_flex_down[t] += a_down[t]
            asset_var_sq[t] += asset_std[t] ** 2

        response_times.append(response_time_s)
        per_asset_results.append(
            {
                "asset_id": asset_id,
                "asset_type": asset_type,
                "response_time_s": _round4(response_time_s),
                "nominal_flex_up_kw": _round_series(a_up),
                "nominal_flex_down_kw": _round_series(a_down),
                "available_energy_up_kwh": (
                    _round4(energy_up_kwh) if energy_up_kwh is not None else None
                ),
                "available_energy_down_kwh": (
                    _round4(energy_down_kwh) if energy_down_kwh is not None else None
                ),
                "available_energy_up_kwh_series": (
                    _round_series(energy_up_series)
                    if energy_up_series is not None
                    else None
                ),
                "available_energy_down_kwh_series": (
                    _round_series(energy_down_series)
                    if energy_down_series is not None
                    else None
                ),
                "baseline_curtailment_up_kw": (
                    _round_series(curtail_up_series)
                    if curtail_up_series is not None
                    else None
                ),
                "baseline_curtailment_down_kw": (
                    _round_series(curtail_down_series)
                    if curtail_down_series is not None
                    else None
                ),
            }
        )

    # Apply hard site grid import / export constraints (incl. Befo zero-export)
    nominal_up: list[float] = []
    nominal_down: list[float] = []
    stochastic_up: list[float] = []
    stochastic_down: list[float] = []
    conservative_up: list[float] = []
    conservative_down: list[float] = []
    effective_std: list[float] = []

    export_clipped_intervals = 0
    import_clipped_intervals = 0

    for t in range(horizon_steps):
        base_net = baseline_net_grid[t]
        nom_u = raw_flex_up[t]
        nom_d = raw_flex_down[t]

        # flex_up reduces net grid withdrawal: new_net = base_net - flex_up >= -export_limit
        if grid_export_limit_kw is not None:
            max_grid_up = max(0.0, base_net + grid_export_limit_kw)
            if nom_u > max_grid_up:
                export_clipped_intervals += 1
                nom_u = max_grid_up

        # flex_down increases net grid withdrawal: new_net = base_net + flex_down <= import_limit
        if grid_import_limit_kw is not None:
            max_grid_down = max(0.0, grid_import_limit_kw - base_net)
            if nom_d > max_grid_down:
                import_clipped_intervals += 1
                nom_d = max_grid_down

        sigma_t = math.hypot(portfolio_std[t], math.sqrt(asset_var_sq[t]))
        effective_std.append(sigma_t)

        # Stochastic region: tightened by z * sigma_t
        stoch_u = max(0.0, nom_u - z_score * sigma_t)
        stoch_d = max(0.0, nom_d - z_score * sigma_t)

        # Conservative region: guaranteed <= stochastic <= nominal
        if worst_case_margin is not None:
            cons_u = min(stoch_u, max(0.0, nom_u - worst_case_margin[t]))
            cons_d = min(stoch_d, max(0.0, nom_d - worst_case_margin[t]))
        else:
            margin_u = max(
                _DEFAULT_CONSERVATIVE_SIGMA_MULTIPLIER * sigma_t,
                reserve_margin_fraction * nom_u,
            )
            margin_d = max(
                _DEFAULT_CONSERVATIVE_SIGMA_MULTIPLIER * sigma_t,
                reserve_margin_fraction * nom_d,
            )
            cons_u = min(stoch_u, max(0.0, nom_u - margin_u))
            cons_d = min(stoch_d, max(0.0, nom_d - margin_d))

        nominal_up.append(nom_u)
        nominal_down.append(nom_d)
        stochastic_up.append(stoch_u)
        stochastic_down.append(stoch_d)
        conservative_up.append(cons_u)
        conservative_down.append(cons_d)

    # Round outputs while preserving strict 0 <= conservative <= stochastic <= nominal
    nom_up_r = _round_series(nominal_up)
    nom_dn_r = _round_series(nominal_down)
    stoch_up_r = [
        min(n, round(s, 4)) for n, s in zip(nom_up_r, stochastic_up, strict=True)
    ]
    stoch_dn_r = [
        min(n, round(s, 4)) for n, s in zip(nom_dn_r, stochastic_down, strict=True)
    ]
    cons_up_r = [
        min(s, round(c, 4)) for s, c in zip(stoch_up_r, conservative_up, strict=True)
    ]
    cons_dn_r = [
        min(s, round(c, 4)) for s, c in zip(stoch_dn_r, conservative_down, strict=True)
    ]

    fastest_rt = _round4(min(response_times)) if response_times else None
    slowest_rt = _round4(max(response_times)) if response_times else None

    return {
        "horizon_steps": horizon_steps,
        "timestep_minutes": _round4(timestep_minutes),
        "dt_hours": _round4(dt_hours),
        "confidence_level": _round4(confidence_level),
        "z_score": _round4(z_score),
        "grid_import_limit_kw": (
            _round4(grid_import_limit_kw) if grid_import_limit_kw is not None else None
        ),
        "grid_export_limit_kw": (
            _round4(grid_export_limit_kw) if grid_export_limit_kw is not None else None
        ),
        "zero_export_enforced": (
            grid_export_limit_kw is not None and grid_export_limit_kw <= 0.0
        ),
        "baseline_net_grid_kw": _round_series(baseline_net_grid),
        "effective_uncertainty_std_kw": _round_series(effective_std),
        "nominal_flex_up_kw": nom_up_r,
        "nominal_flex_down_kw": nom_dn_r,
        "stochastic_flex_up_kw": stoch_up_r,
        "stochastic_flex_down_kw": stoch_dn_r,
        "conservative_flex_up_kw": cons_up_r,
        "conservative_flex_down_kw": cons_dn_r,
        "per_asset": per_asset_results,
        "summary": {
            "nominal_peak_flex_up_kw": max(nom_up_r, default=0.0),
            "nominal_peak_flex_down_kw": max(nom_dn_r, default=0.0),
            "stochastic_peak_flex_up_kw": max(stoch_up_r, default=0.0),
            "stochastic_peak_flex_down_kw": max(stoch_dn_r, default=0.0),
            "conservative_peak_flex_up_kw": max(cons_up_r, default=0.0),
            "conservative_peak_flex_down_kw": max(cons_dn_r, default=0.0),
            "conservative_min_flex_up_kw": min(cons_up_r, default=0.0),
            "conservative_min_flex_down_kw": min(cons_dn_r, default=0.0),
            "nominal_energy_up_kwh": _round4(sum(nominal_up) * dt_hours),
            "nominal_energy_down_kwh": _round4(sum(nominal_down) * dt_hours),
            "stochastic_energy_up_kwh": _round4(sum(stochastic_up) * dt_hours),
            "stochastic_energy_down_kwh": _round4(sum(stochastic_down) * dt_hours),
            "conservative_energy_up_kwh": _round4(sum(conservative_up) * dt_hours),
            "conservative_energy_down_kwh": _round4(sum(conservative_down) * dt_hours),
            "export_clipped_intervals": export_clipped_intervals,
            "import_clipped_intervals": import_clipped_intervals,
            "fastest_response_time_s": fastest_rt,
            "slowest_response_time_s": slowest_rt,
        },
    }


# ---------------------------------------------------------------------------
# Public API 2: Static European Market Eligibility (NL / SE / BE)
# ---------------------------------------------------------------------------


def _max_sustained_power(series: Sequence[float], window_intervals: int) -> float:
    """Return the maximum power sustainable across ``window_intervals`` consecutive steps."""
    n = len(series)
    if n == 0 or window_intervals <= 0 or n < window_intervals:
        return 0.0
    best = 0.0
    for start in range(n - window_intervals + 1):
        window_min = min(series[start : start + window_intervals])
        if window_min > best:
            best = window_min
    return best


def _extract_response_qualified_series(
    *,
    flex_region: Mapping[str, Any],
    base_up: list[float],
    base_down: list[float],
    nominal_up: list[float],
    nominal_down: list[float],
    max_activation_time_s: float,
    sustained_duration_hours: float,
) -> tuple[list[float], list[float], float | None, bool]:
    """Filter flexibility by asset activation response time and energy endurance.

    Returns ``(qualified_up, qualified_down, fastest_response_time_s, has_fast_asset)``.
    """
    n = len(base_up)
    per_asset = flex_region.get("per_asset")

    if isinstance(per_asset, Sequence) and not isinstance(per_asset, (str, bytes)):
        if len(per_asset) == 0:
            # Explicit empty asset portfolio
            return [0.0] * n, [0.0] * n, None, False

        raw_fast_up = [0.0] * n
        raw_fast_down = [0.0] * n
        all_response_times: list[float] = []
        any_fast = False

        for idx, asset in enumerate(per_asset):
            if not isinstance(asset, Mapping):
                raise ValueError(f"flex_region.per_asset[{idx}] must be a dict")
            rt = _require_non_negative_float(
                asset.get("response_time_s", 0.0),
                f"per_asset[{idx}].response_time_s",
            )
            all_response_times.append(rt)
            if rt > max_activation_time_s:
                continue
            any_fast = True
            a_up = _expand_series(
                asset.get("nominal_flex_up_kw", 0.0),
                n,
                f"per_asset[{idx}].nominal_flex_up_kw",
                non_negative=True,
            )
            a_down = _expand_series(
                asset.get("nominal_flex_down_kw", 0.0),
                n,
                f"per_asset[{idx}].nominal_flex_down_kw",
                non_negative=True,
            )
            # Enforce per-interval storage energy endurance over the required
            # sustained duration, falling back to scalar summary fields only
            # when per-interval series are omitted by a hand-crafted caller dict.
            e_up_series_raw = asset.get("available_energy_up_kwh_series")
            e_down_series_raw = asset.get("available_energy_down_kwh_series")
            e_up_scalar_raw = asset.get("available_energy_up_kwh")
            e_down_scalar_raw = asset.get("available_energy_down_kwh")

            if e_up_series_raw is not None:
                e_up_series: list[float] | None = _expand_series(
                    e_up_series_raw,
                    n,
                    f"per_asset[{idx}].available_energy_up_kwh_series",
                    non_negative=True,
                )
            elif e_up_scalar_raw is not None:
                e_up_scalar = _require_non_negative_float(
                    e_up_scalar_raw,
                    f"per_asset[{idx}].available_energy_up_kwh",
                )
                e_up_series = [e_up_scalar] * n
            else:
                e_up_series = None

            if e_down_series_raw is not None:
                e_down_series: list[float] | None = _expand_series(
                    e_down_series_raw,
                    n,
                    f"per_asset[{idx}].available_energy_down_kwh_series",
                    non_negative=True,
                )
            elif e_down_scalar_raw is not None:
                e_down_scalar = _require_non_negative_float(
                    e_down_scalar_raw,
                    f"per_asset[{idx}].available_energy_down_kwh",
                )
                e_down_series = [e_down_scalar] * n
            else:
                e_down_series = None

            # Baseline-power curtailment requires zero stored energy (stopping
            # charging -> upward flex) or zero charging headroom (stopping
            # discharging -> downward flex).
            curtail_up = _expand_series(
                asset.get("baseline_curtailment_up_kw"),
                n,
                f"per_asset[{idx}].baseline_curtailment_up_kw",
                default=0.0,
                non_negative=True,
            )
            curtail_down = _expand_series(
                asset.get("baseline_curtailment_down_kw"),
                n,
                f"per_asset[{idx}].baseline_curtailment_down_kw",
                default=0.0,
                non_negative=True,
            )

            for t in range(n):
                if e_up_series is not None:
                    cap_up_t = e_up_series[t] / sustained_duration_hours + curtail_up[t]
                    u_val = min(a_up[t], cap_up_t)
                else:
                    u_val = a_up[t]
                if e_down_series is not None:
                    cap_down_t = (
                        e_down_series[t] / sustained_duration_hours + curtail_down[t]
                    )
                    d_val = min(a_down[t], cap_down_t)
                else:
                    d_val = a_down[t]
                raw_fast_up[t] += u_val
                raw_fast_down[t] += d_val

        fastest_rt = min(all_response_times) if all_response_times else None
        if not any_fast:
            return [0.0] * n, [0.0] * n, fastest_rt, False

        qualified_up: list[float] = []
        qualified_down: list[float] = []
        for t in range(n):
            if nominal_up[t] > 0.0:
                scale_u = min(1.0, base_up[t] / nominal_up[t])
                qualified_up.append(min(base_up[t], raw_fast_up[t] * scale_u))
            else:
                qualified_up.append(0.0)
            if nominal_down[t] > 0.0:
                scale_d = min(1.0, base_down[t] / nominal_down[t])
                qualified_down.append(min(base_down[t], raw_fast_down[t] * scale_d))
            else:
                qualified_down.append(0.0)
        return qualified_up, qualified_down, fastest_rt, True

    # Fallback for caller-provided compact flex_region dicts without per_asset
    summary = flex_region.get("summary")
    summary_rt = (
        summary.get("fastest_response_time_s") if isinstance(summary, Mapping) else None
    )
    raw_rt = flex_region.get("response_time_s", summary_rt)
    if raw_rt is None:
        return list(base_up), list(base_down), None, True

    rt_val = _require_non_negative_float(raw_rt, "response_time_s")
    if rt_val > max_activation_time_s:
        return [0.0] * n, [0.0] * n, rt_val, False
    return list(base_up), list(base_down), rt_val, True


def evaluate_market_eligibility(
    flex_region: dict[str, Any],
    country: str,
) -> dict[str, Any]:
    """Evaluate static Market Eligibility across European 15-min MTU services.

    Evaluates ``FCR``, ``aFRR``, ``mFRR``, ``DAY_AHEAD``, ``INTRADAY``, and
    ``CONGESTION_MANAGEMENT`` for ``NL`` (TenneT / GOPACS), ``SE`` (SvK), and
    ``BE`` (Elia) against the conservative Flexibility Region.

    Args:
        flex_region: Output dict from ``compute_flexibility_region`` (or a
            compatible dict with ``conservative_flex_up_kw`` /
            ``conservative_flex_down_kw`` and ``timestep_minutes``).
        country: ISO-3166 alpha-2 country code (``"NL"``, ``"SE"``, or ``"BE"``).

    Returns:
        Dict with ``country``, ``eligible_services``, and per-service
        qualification details including ``eligible`` and concrete
        ``unmet_requirements``.
    """
    if not isinstance(flex_region, Mapping):
        raise ValueError("flex_region must be a mapping/dict")
    if not isinstance(country, str) or not country.strip():
        raise ValueError("country must be a non-empty string (NL, SE, or BE)")

    country_code = country.strip().upper()
    if country_code not in _MARKET_RULES:
        supported = ", ".join(sorted(_MARKET_RULES))
        raise ValueError(
            f"Unsupported country '{country}'. Supported countries: {supported}"
        )

    timestep_minutes = _require_positive_float(
        flex_region.get("timestep_minutes", _DEFAULT_TIMESTEP_MINUTES),
        "timestep_minutes",
    )

    # Prefer conservative region for bankable qualification; fall back if compact input
    raw_up = flex_region.get(
        "conservative_flex_up_kw",
        flex_region.get(
            "stochastic_flex_up_kw",
            flex_region.get("nominal_flex_up_kw", []),
        ),
    )
    raw_down = flex_region.get(
        "conservative_flex_down_kw",
        flex_region.get(
            "stochastic_flex_down_kw",
            flex_region.get("nominal_flex_down_kw", []),
        ),
    )
    base_up = _require_series(raw_up, "conservative_flex_up_kw", non_negative=True)
    base_down = _require_series(
        raw_down, "conservative_flex_down_kw", non_negative=True
    )
    if len(base_up) != len(base_down):
        raise ValueError(
            f"flex_up length ({len(base_up)}) must match flex_down length ({len(base_down)})"
        )
    horizon_steps = len(base_up)

    nominal_up = _expand_series(
        flex_region.get("nominal_flex_up_kw", base_up),
        horizon_steps,
        "nominal_flex_up_kw",
        non_negative=True,
    )
    nominal_down = _expand_series(
        flex_region.get("nominal_flex_down_kw", base_down),
        horizon_steps,
        "nominal_flex_down_kw",
        non_negative=True,
    )

    rules = _MARKET_RULES[country_code]
    services_out: dict[str, dict[str, Any]] = {}
    eligible_services: list[str] = []

    for service_name in _SERVICE_ORDER:
        rule = rules[service_name]
        required_intervals = max(
            1, math.ceil(rule.min_sustained_minutes / timestep_minutes)
        )
        sustained_hours = (required_intervals * timestep_minutes) / 60.0
        horizon_minutes = horizon_steps * timestep_minutes

        qualified_up, qualified_down, fastest_rt, has_fast_asset = (
            _extract_response_qualified_series(
                flex_region=flex_region,
                base_up=base_up,
                base_down=base_down,
                nominal_up=nominal_up,
                nominal_down=nominal_down,
                max_activation_time_s=rule.max_activation_time_s,
                sustained_duration_hours=sustained_hours,
            )
        )

        unmet: list[str] = []

        if horizon_steps < required_intervals:
            unmet.append(
                f"Horizon duration {horizon_minutes:.1f} min ({horizon_steps} intervals) "
                f"is shorter than required sustained duration {rule.min_sustained_minutes:.1f} min "
                f"({required_intervals} intervals)"
            )

        if not has_fast_asset:
            if fastest_rt is not None:
                unmet.append(
                    f"Fastest asset activation response time {fastest_rt:.1f} s exceeds "
                    f"{service_name} limit of {rule.max_activation_time_s:.1f} s"
                )
            else:
                unmet.append(
                    f"No participating assets meet {service_name} activation time "
                    f"limit of {rule.max_activation_time_s:.1f} s"
                )

        sustained_up = _max_sustained_power(qualified_up, required_intervals)
        sustained_down = _max_sustained_power(qualified_down, required_intervals)
        sym_series = [
            min(u, d) for u, d in zip(qualified_up, qualified_down, strict=True)
        ]
        sustained_sym = _max_sustained_power(sym_series, required_intervals)

        eligible_directions: list[str] = []
        if rule.symmetric_required:
            if sustained_sym >= rule.min_bid_kw:
                eligible_directions = ["symmetric"]
            else:
                if max(sustained_up, sustained_down) >= rule.min_bid_kw:
                    unmet.append(
                        f"{service_name} in {country_code} requires symmetric upward and "
                        f"downward flexibility >= {rule.min_bid_kw:.1f} kW "
                        f"(sustained symmetric: {sustained_sym:.1f} kW; "
                        f"up: {sustained_up:.1f} kW, down: {sustained_down:.1f} kW)"
                    )
                else:
                    unmet.append(
                        f"Sustained symmetric flexibility {sustained_sym:.1f} kW "
                        f"(up: {sustained_up:.1f} kW, down: {sustained_down:.1f} kW) "
                        f"is below {service_name} minimum bid size {rule.min_bid_kw:.1f} kW"
                    )
        else:
            if sustained_up >= rule.min_bid_kw:
                eligible_directions.append("up")
            if sustained_down >= rule.min_bid_kw:
                eligible_directions.append("down")
            if not eligible_directions:
                unmet.append(
                    f"Sustained flexibility (up: {sustained_up:.1f} kW, "
                    f"down: {sustained_down:.1f} kW) is below {service_name} "
                    f"minimum bid size {rule.min_bid_kw:.1f} kW"
                )

        is_eligible = len(unmet) == 0
        if is_eligible:
            eligible_services.append(service_name)

        services_out[service_name] = {
            "eligible": is_eligible,
            "operator": rule.operator,
            "eligible_directions": eligible_directions,
            "qualified_flex_up_kw": _round4(sustained_up),
            "qualified_flex_down_kw": _round4(sustained_down),
            "qualified_symmetric_kw": _round4(sustained_sym),
            "requirements": {
                "min_bid_kw": rule.min_bid_kw,
                "symmetric_required": rule.symmetric_required,
                "max_activation_time_s": rule.max_activation_time_s,
                "min_sustained_minutes": rule.min_sustained_minutes,
                "required_intervals": required_intervals,
            },
            "unmet_requirements": unmet,
            "notes": rule.notes,
        }

    return {
        "country": country_code,
        "timestep_minutes": _round4(timestep_minutes),
        "horizon_steps": horizon_steps,
        "eligible_services": eligible_services,
        "services": services_out,
    }


# ---------------------------------------------------------------------------
# Public API 3: 15-min MTU BRP Imbalance Settlement & ADR 0003 Valuation
# ---------------------------------------------------------------------------


def _retail_energy_cost_eur(
    net_grid_kw: Sequence[float],
    retail_tariff_eur_per_mwh: Sequence[float],
    export_tariff_eur_per_mwh: Sequence[float],
    dt_hours: float,
) -> tuple[float, float, float]:
    """Compute (net_retail_cost_eur, total_import_kwh, total_export_kwh)."""
    cost_eur = 0.0
    import_kwh = 0.0
    export_kwh = 0.0
    for p_kw, imp_price, exp_price in zip(
        net_grid_kw,
        retail_tariff_eur_per_mwh,
        export_tariff_eur_per_mwh,
        strict=True,
    ):
        if p_kw >= 0.0:
            e_imp = p_kw * dt_hours
            import_kwh += e_imp
            cost_eur += e_imp * (imp_price / 1000.0)
        else:
            e_exp = (-p_kw) * dt_hours
            export_kwh += e_exp
            cost_eur -= e_exp * (exp_price / 1000.0)
    return cost_eur, import_kwh, export_kwh


def settle_brp_imbalance_and_valuation(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute 15-minute MTU BRP imbalance settlement and ADR 0003 economic valuation.

    Integrates power (kW) to energy (kWh) via ``dt_hours = timestep_minutes / 60.0``
    (0.25 h for European 15-min MTU), computes per-interval deviation, imbalance
    volume, and BRP imbalance settlement cost, and keeps ``market_revenue_eur``
    (capacity + activation payments) strictly separated from ``avoided_cost_eur``
    (behind-the-meter retail electricity bill savings vs baseline).

    Args:
        payload: Dict with keys:
            - ``committed_schedule_kw``: sequence[float] (committed net grid power kW).
            - ``actual_net_grid_kw``: sequence[float] (actual net grid power kW).
            - ``baseline_net_grid_kw``: optional sequence[float] (baseline net grid
              power kW; defaults to ``committed_schedule_kw``).
            - ``imbalance_price_eur_per_mwh``: float or sequence[float] (EUR/MWh).
            - ``imbalance_shortage_price_eur_per_mwh``: optional float or sequence[float]
              for dual-price shortage settlement (EUR/MWh).
            - ``imbalance_surplus_price_eur_per_mwh``: optional float or sequence[float]
              for dual-price surplus settlement (EUR/MWh).
            - ``retail_tariff_eur_per_mwh``: float or sequence[float] (EUR/MWh, default 0.0).
            - ``export_tariff_eur_per_mwh``: optional float or sequence[float] (EUR/MWh, default 0.0).
            - ``capacity_payment_eur``: float (gross capacity revenue EUR, default 0.0).
            - ``activation_payment_eur``: float (gross activation revenue EUR, default 0.0).
            - ``baseline_imbalance_cost_eur``: optional float (baseline imbalance cost EUR).
            - ``baseline_committed_schedule_kw``: optional sequence[float] to compute
              baseline imbalance cost if ``baseline_imbalance_cost_eur`` is omitted.
            - ``timestep_minutes``: float > 0 (default 15).
            - ``settlement_mode``: ``"signed_ebgl"`` (default, ENTSO-E EBGL Art. 55) or
              ``"symmetric_penalty"`` (penalizes absolute deviation at ``abs(price)``).

    Returns:
        Dict with per-interval deviations, imbalance volumes & costs, strictly
        separated ``market_revenue_eur`` and ``avoided_cost_eur`` (ADR 0003),
        ``net_economic_benefit_eur``, and explicit deltas vs baseline
        (``net_benefit_delta_eur``, ``peak_demand_delta_kw``,
        ``peak_demand_delta_pct``, ``imbalance_cost_delta_eur``).
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping/dict")

    timestep_minutes = _require_positive_float(
        payload.get("timestep_minutes", _DEFAULT_TIMESTEP_MINUTES),
        "timestep_minutes",
    )
    dt_hours = timestep_minutes / 60.0

    settlement_mode_raw = payload.get("settlement_mode", "signed_ebgl")
    if (
        not isinstance(settlement_mode_raw, str)
        or settlement_mode_raw not in _SUPPORTED_SETTLEMENT_MODES
    ):
        supported_modes = ", ".join(sorted(_SUPPORTED_SETTLEMENT_MODES))
        raise ValueError(
            f"Unsupported settlement_mode '{settlement_mode_raw}'. Supported: {supported_modes}"
        )
    settlement_mode = settlement_mode_raw

    committed = _require_series(
        payload.get("committed_schedule_kw", []),
        "committed_schedule_kw",
    )
    actual = _require_series(
        payload.get("actual_net_grid_kw", []),
        "actual_net_grid_kw",
    )
    if len(committed) != len(actual):
        raise ValueError(
            f"committed_schedule_kw length ({len(committed)}) must match "
            f"actual_net_grid_kw length ({len(actual)})"
        )
    n = len(committed)

    if (
        "baseline_net_grid_kw" in payload
        and payload["baseline_net_grid_kw"] is not None
    ):
        baseline = _require_series(
            payload["baseline_net_grid_kw"], "baseline_net_grid_kw"
        )
        if len(baseline) != n:
            raise ValueError(
                f"baseline_net_grid_kw length ({len(baseline)}) must match "
                f"committed_schedule_kw length ({n})"
            )
    else:
        baseline = list(committed)

    imbalance_price = _expand_series(
        payload.get("imbalance_price_eur_per_mwh", 0.0),
        n,
        "imbalance_price_eur_per_mwh",
        default=0.0,
    )
    shortage_price = (
        _expand_series(
            payload["imbalance_shortage_price_eur_per_mwh"],
            n,
            "imbalance_shortage_price_eur_per_mwh",
        )
        if payload.get("imbalance_shortage_price_eur_per_mwh") is not None
        else imbalance_price
    )
    surplus_price = (
        _expand_series(
            payload["imbalance_surplus_price_eur_per_mwh"],
            n,
            "imbalance_surplus_price_eur_per_mwh",
        )
        if payload.get("imbalance_surplus_price_eur_per_mwh") is not None
        else imbalance_price
    )

    retail_tariff = _expand_series(
        payload.get("retail_tariff_eur_per_mwh", 0.0),
        n,
        "retail_tariff_eur_per_mwh",
        default=0.0,
    )
    export_tariff = _expand_series(
        payload.get("export_tariff_eur_per_mwh", 0.0),
        n,
        "export_tariff_eur_per_mwh",
        default=0.0,
    )

    capacity_payment_eur = _require_finite_float(
        payload.get("capacity_payment_eur", 0.0),
        "capacity_payment_eur",
    )
    activation_payment_eur = _require_finite_float(
        payload.get("activation_payment_eur", 0.0),
        "activation_payment_eur",
    )

    # Per-interval BRP deviation & imbalance settlement
    deviation_kw: list[float] = []
    signed_imbalance_kwh: list[float] = []
    imbalance_volume_kwh: list[float] = []
    interval_imbalance_cost_eur: list[float] = []

    for t in range(n):
        dev_kw = actual[t] - committed[t]
        signed_kwh = dev_kw * dt_hours
        vol_kwh = abs(signed_kwh)

        if settlement_mode == "symmetric_penalty":
            price_mwh = abs(shortage_price[t] if dev_kw >= 0.0 else surplus_price[t])
            cost_t = vol_kwh * (price_mwh / 1000.0)
        else:
            # ENTSO-E EBGL Art. 55 signed single/dual pricing:
            # dev_kw > 0 (short) settled at shortage_price; dev_kw < 0 (long) at surplus_price
            price_mwh = shortage_price[t] if dev_kw >= 0.0 else surplus_price[t]
            cost_t = signed_kwh * (price_mwh / 1000.0)

        deviation_kw.append(dev_kw)
        signed_imbalance_kwh.append(signed_kwh)
        imbalance_volume_kwh.append(vol_kwh)
        interval_imbalance_cost_eur.append(cost_t)

    total_imbalance_volume_kwh = sum(imbalance_volume_kwh)
    net_imbalance_kwh = sum(signed_imbalance_kwh)
    imbalance_cost_eur = sum(interval_imbalance_cost_eur)

    # Baseline imbalance cost for delta comparison
    if payload.get("baseline_imbalance_cost_eur") is not None:
        baseline_imbalance_cost_eur = _require_finite_float(
            payload["baseline_imbalance_cost_eur"],
            "baseline_imbalance_cost_eur",
        )
    elif payload.get("baseline_committed_schedule_kw") is not None:
        base_committed = _require_series(
            payload["baseline_committed_schedule_kw"],
            "baseline_committed_schedule_kw",
        )
        if len(base_committed) != n:
            raise ValueError(
                f"baseline_committed_schedule_kw length ({len(base_committed)}) "
                f"must match horizon ({n})"
            )
        base_imb_cost = 0.0
        for t in range(n):
            b_dev = baseline[t] - base_committed[t]
            b_signed_kwh = b_dev * dt_hours
            if settlement_mode == "symmetric_penalty":
                b_price = abs(shortage_price[t] if b_dev >= 0.0 else surplus_price[t])
                base_imb_cost += abs(b_signed_kwh) * (b_price / 1000.0)
            else:
                b_price = shortage_price[t] if b_dev >= 0.0 else surplus_price[t]
                base_imb_cost += b_signed_kwh * (b_price / 1000.0)
        baseline_imbalance_cost_eur = base_imb_cost
    else:
        baseline_imbalance_cost_eur = 0.0

    # ADR 0003: strict separation of market_revenue_eur vs avoided_cost_eur
    market_revenue_eur = capacity_payment_eur + activation_payment_eur

    baseline_retail_cost_eur, baseline_import_kwh, baseline_export_kwh = (
        _retail_energy_cost_eur(baseline, retail_tariff, export_tariff, dt_hours)
    )
    actual_retail_cost_eur, actual_import_kwh, actual_export_kwh = (
        _retail_energy_cost_eur(actual, retail_tariff, export_tariff, dt_hours)
    )
    avoided_cost_eur = baseline_retail_cost_eur - actual_retail_cost_eur

    net_economic_benefit_eur = (
        market_revenue_eur + avoided_cost_eur - imbalance_cost_eur
    )
    imbalance_cost_delta_eur = imbalance_cost_eur - baseline_imbalance_cost_eur
    net_benefit_delta_eur = (
        market_revenue_eur + avoided_cost_eur - imbalance_cost_delta_eur
    )

    baseline_peak_demand_kw = max((max(0.0, p) for p in baseline), default=0.0)
    actual_peak_demand_kw = max((max(0.0, p) for p in actual), default=0.0)
    peak_demand_delta_kw = actual_peak_demand_kw - baseline_peak_demand_kw
    peak_demand_delta_pct = (
        (peak_demand_delta_kw / baseline_peak_demand_kw) * 100.0
        if baseline_peak_demand_kw > 0.0
        else 0.0
    )

    return {
        "horizon_steps": n,
        "timestep_minutes": _round4(timestep_minutes),
        "dt_hours": _round4(dt_hours),
        "settlement_mode": settlement_mode,
        "deviation_kw": _round_series(deviation_kw),
        "signed_imbalance_kwh": _round_series(signed_imbalance_kwh),
        "imbalance_volume_kwh": _round_series(imbalance_volume_kwh),
        "interval_imbalance_cost_eur": _round_series(interval_imbalance_cost_eur),
        "total_imbalance_volume_kwh": _round4(total_imbalance_volume_kwh),
        "net_imbalance_kwh": _round4(net_imbalance_kwh),
        "imbalance_cost_eur": _round4(imbalance_cost_eur),
        "baseline_imbalance_cost_eur": _round4(baseline_imbalance_cost_eur),
        # ADR 0003: Gross Market Revenue strictly separated from Avoided Cost Savings
        "capacity_payment_eur": _round4(capacity_payment_eur),
        "activation_payment_eur": _round4(activation_payment_eur),
        "market_revenue_eur": _round4(market_revenue_eur),
        "baseline_retail_cost_eur": _round4(baseline_retail_cost_eur),
        "actual_retail_cost_eur": _round4(actual_retail_cost_eur),
        "avoided_cost_eur": _round4(avoided_cost_eur),
        "net_economic_benefit_eur": _round4(net_economic_benefit_eur),
        # Energy totals
        "baseline_import_kwh": _round4(baseline_import_kwh),
        "baseline_export_kwh": _round4(baseline_export_kwh),
        "actual_import_kwh": _round4(actual_import_kwh),
        "actual_export_kwh": _round4(actual_export_kwh),
        # Explicit deltas vs baseline (CONTEXT.md KPI rule)
        "baseline_peak_demand_kw": _round4(baseline_peak_demand_kw),
        "actual_peak_demand_kw": _round4(actual_peak_demand_kw),
        "net_benefit_delta_eur": _round4(net_benefit_delta_eur),
        "peak_demand_delta_kw": _round4(peak_demand_delta_kw),
        "peak_demand_delta_pct": _round4(peak_demand_delta_pct),
        "imbalance_cost_delta_eur": _round4(imbalance_cost_delta_eur),
    }
