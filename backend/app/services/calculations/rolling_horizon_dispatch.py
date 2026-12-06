"""Rolling-horizon day-ahead to near-real-time dispatch engine and study KPIs.

Pure calculation module (stdlib-only, no DB/network/I/O, dict in / dict out).

Domain alignment:
- DigiRES WP3 T3.3 / KER4: receding-horizon dispatch correcting day-ahead
  BRP schedule deviations using BESS and PV curtailment under hard SoC,
  power rating, and grid connection (including Befo zero-export) constraints.
- ADR 0001: grid-centric flexibility directionality (`bess_power_kw > 0` is
  discharge / `flex_up`; `< 0` is charge / `flex_down`).
- ADR 0003: strict separation of gross flexibility market revenue
  (`market_revenue_eur`) from behind-the-meter retail bill savings
  (`avoided_cost_eur`).
- DigiRES Objectives O1-O5 (`CONTEXT.md`) & `PRODUCT.md` Principles 1-2:
  reproducible SHA-256 study manifests and explicit baseline-delta scorecards.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

# ---------------------------------------------------------------------------
# Module-level fallback constants
# ---------------------------------------------------------------------------
_MANIFEST_VERSION: str = "1.0.0"

_DEFAULT_TIMESTEP_MINUTES: float = 60.0
_DEFAULT_LOOKAHEAD_STEPS: int = 4
_DEFAULT_IMBALANCE_PRICE_EUR_PER_MWH: float = 120.0
_DEFAULT_RETAIL_TARIFF_EUR_PER_MWH: float = 250.0
_DEFAULT_CO2_KG_PER_KWH: float = 0.25

_DEFAULT_BESS_MIN_SOC: float = 0.1
_DEFAULT_BESS_MAX_SOC: float = 0.9
_DEFAULT_BESS_INITIAL_SOC: float = 0.5
_DEFAULT_BESS_EFFICIENCY: float = 0.95

_TOLERANCE: float = 1e-9
_FLOAT_SNAP: float = 1e-12

# DigiRES O1-O5 default percentage-delta targets vs a named baseline scenario.
_DEFAULT_DIGIRES_TARGETS: dict[str, float] = {
    "payback_time_delta_pct": -10.0,  # O1: <= -10.0%
    "faas_market_revenue_delta_pct": 20.0,  # O1/O4: >= +20.0%
    "self_consumption_delta_pct": 10.0,  # O5: >= +10.0%
    "peak_demand_delta_pct": -15.0,  # O5: <= -15.0%
    "grid_import_delta_pct": -10.0,  # O5: <= -10.0%
    "co2_delta_pct": -15.0,  # O3: <= -15.0%
}

# Target metadata: (objective_code, canonical_kpi, aliases, direction)
_OBJECTIVE_SPECS: dict[str, tuple[str, str, tuple[str, ...], str]] = {
    "payback_time_delta_pct": (
        "O1",
        "payback_time_years",
        ("payback_time_years",),
        "lower_is_better",
    ),
    "faas_market_revenue_delta_pct": (
        "O1/O4",
        "market_revenue_eur",
        ("market_revenue_eur",),
        "higher_is_better",
    ),
    "self_consumption_delta_pct": (
        "O5",
        "self_consumption_pct",
        ("self_consumption_pct",),
        "higher_is_better",
    ),
    "peak_demand_delta_pct": (
        "O5",
        "peak_demand_kw",
        ("peak_demand_kw", "peak_import_kw"),
        "lower_is_better",
    ),
    "grid_import_delta_pct": (
        "O5",
        "grid_import_kwh",
        ("grid_import_kwh", "total_grid_import_kwh"),
        "lower_is_better",
    ),
    "co2_delta_pct": (
        "O3",
        "co2_kg",
        ("co2_kg",),
        "lower_is_better",
    ),
}

# Standard DigiRES metrics tracked as deltas beyond the 6 target objectives.
_EXTRA_STANDARD_METRICS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("avoided_cost_eur", ("avoided_cost_eur",)),
    ("self_sufficiency_pct", ("self_sufficiency_pct",)),
    ("curtailment_kwh", ("curtailment_kwh", "total_pv_curtailed_kwh")),
    ("imbalance_cost_eur", ("imbalance_cost_eur",)),
)


# ---------------------------------------------------------------------------
# Validation & canonicalization helpers
# ---------------------------------------------------------------------------
def _require_dict(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"'{name}' must be a dict.")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"'{name}' must be a finite number, not {type(value).__name__}."
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"'{name}' must be finite (got {value!r}).")
    if strictly_positive and result <= 0.0:
        raise ValueError(f"'{name}' must be > 0 (got {result}).")
    if min_value is not None and result < min_value:
        raise ValueError(f"'{name}' must be >= {min_value} (got {result}).")
    if max_value is not None and result > max_value:
        raise ValueError(f"'{name}' must be <= {max_value} (got {result}).")
    return 0.0 if result == 0.0 else result


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be an integer, not {type(value).__name__}.")
    if min_value is not None and value < min_value:
        raise ValueError(f"'{name}' must be >= {min_value} (got {value}).")
    return value


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{name}' must be a non-empty string.")
    return value.strip()


def _require_float_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    non_negative: bool = False,
) -> list[float]:
    if not isinstance(value, list):
        raise ValueError(f"'{name}' must be a list of finite numbers.")
    if len(value) == 0:
        raise ValueError(f"'{name}' must not be empty.")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"'{name}' length ({len(value)}) must match horizon length ({expected_len})."
        )
    min_val = 0.0 if non_negative else None
    return [
        _require_finite_float(item, f"{name}[{idx}]", min_value=min_val)
        for idx, item in enumerate(value)
    ]


def _resolve_scalar_or_series(
    raw: Any,
    name: str,
    horizon: int,
    default: float,
    *,
    non_negative: bool = True,
) -> list[float]:
    if raw is None:
        return [default] * horizon
    if isinstance(raw, list):
        return _require_float_series(
            raw, name, expected_len=horizon, non_negative=non_negative
        )
    scalar = _require_finite_float(raw, name, min_value=0.0 if non_negative else None)
    return [scalar] * horizon


def _canonicalize_json_value(value: Any, path: str) -> Any:
    """Recursively validate and normalize JSON-compatible values for hashing."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float at '{path}': {value!r}")
        return 0.0 if value == 0.0 else value
    if isinstance(value, (list, tuple)):
        return [
            _canonicalize_json_value(item, f"{path}[{idx}]")
            for idx, item in enumerate(value)
        ]
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError(
                    f"Manifest dict keys must be strings (got {type(k).__name__} at '{path}')."
                )
            normalized[k] = _canonicalize_json_value(v, f"{path}.{k}")
        return normalized
    raise ValueError(f"Unsupported non-JSON type {type(value).__name__} at '{path}'.")


def _sha256_canonical(obj: Any, path: str) -> str:
    canonical = _canonicalize_json_value(obj, path)
    encoded = json.dumps(
        canonical,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _clamp_grid_target(
    target: float,
    grid_min: float | None,
    grid_max: float | None,
) -> float:
    result = target
    if grid_min is not None and result < grid_min:
        result = grid_min
    if grid_max is not None and result > grid_max:
        result = grid_max
    return result


# ---------------------------------------------------------------------------
# 1. Rolling-Horizon Day-Ahead to Near-Real-Time Dispatch Engine
# ---------------------------------------------------------------------------
def _parse_bess_config(raw_bess: Any) -> dict[str, float]:
    if raw_bess is None:
        return {
            "capacity_kwh": 0.0,
            "max_charge_kw": 0.0,
            "max_discharge_kw": 0.0,
            "min_soc": _DEFAULT_BESS_MIN_SOC,
            "max_soc": _DEFAULT_BESS_MAX_SOC,
            "initial_soc": _DEFAULT_BESS_INITIAL_SOC,
            "charge_efficiency": _DEFAULT_BESS_EFFICIENCY,
            "discharge_efficiency": _DEFAULT_BESS_EFFICIENCY,
        }
    bess = _require_dict(raw_bess, "bess")
    capacity_kwh = _require_finite_float(
        bess.get("capacity_kwh", 0.0), "bess.capacity_kwh", min_value=0.0
    )
    max_charge_kw = _require_finite_float(
        bess.get("max_charge_kw", 0.0), "bess.max_charge_kw", min_value=0.0
    )
    max_discharge_kw = _require_finite_float(
        bess.get("max_discharge_kw", 0.0), "bess.max_discharge_kw", min_value=0.0
    )
    min_soc = _require_finite_float(
        bess.get("min_soc", _DEFAULT_BESS_MIN_SOC),
        "bess.min_soc",
        min_value=0.0,
        max_value=1.0,
    )
    max_soc = _require_finite_float(
        bess.get("max_soc", _DEFAULT_BESS_MAX_SOC),
        "bess.max_soc",
        min_value=0.0,
        max_value=1.0,
    )
    if min_soc > max_soc:
        raise ValueError(
            f"'bess.min_soc' ({min_soc}) must be <= 'bess.max_soc' ({max_soc})."
        )
    default_init = (
        _DEFAULT_BESS_INITIAL_SOC
        if min_soc <= _DEFAULT_BESS_INITIAL_SOC <= max_soc
        else (min_soc + max_soc) / 2.0
    )
    initial_soc = _require_finite_float(
        bess.get("initial_soc", default_init),
        "bess.initial_soc",
        min_value=min_soc,
        max_value=max_soc,
    )
    charge_eff = _require_finite_float(
        bess.get("charge_efficiency", _DEFAULT_BESS_EFFICIENCY),
        "bess.charge_efficiency",
        strictly_positive=True,
        max_value=1.0,
    )
    discharge_eff = _require_finite_float(
        bess.get("discharge_efficiency", _DEFAULT_BESS_EFFICIENCY),
        "bess.discharge_efficiency",
        strictly_positive=True,
        max_value=1.0,
    )
    return {
        "capacity_kwh": capacity_kwh,
        "max_charge_kw": max_charge_kw,
        "max_discharge_kw": max_discharge_kw,
        "min_soc": min_soc,
        "max_soc": max_soc,
        "initial_soc": initial_soc,
        "charge_efficiency": charge_eff,
        "discharge_efficiency": discharge_eff,
    }


def _compute_reserved_discharge_kwh(
    start_step: int,
    end_step: int,
    current_price: float,
    committed: list[float],
    forecast_load: list[float],
    forecast_pv: list[float],
    imbalance_prices: list[float],
    grid_min: float | None,
    grid_max: float | None,
    max_charge_kw: float,
    max_discharge_kw: float,
    eta_c: float,
    eta_d: float,
    dt_hours: float,
    usable_capacity_kwh: float,
) -> float:
    """Reserve BESS energy for strictly higher-priced future discharge steps."""
    replenish_kwh = 0.0
    reserved_kwh = 0.0
    for k in range(start_step, end_step):
        u_f = forecast_load[k] - forecast_pv[k]
        target_f = _clamp_grid_target(committed[k], grid_min, grid_max)
        flex_f = u_f - target_f
        if flex_f < 0.0:
            chg_f = min(max_charge_kw, -flex_f)
            replenish_kwh += chg_f * dt_hours * eta_c
        elif flex_f > 0.0 and imbalance_prices[k] > current_price + _FLOAT_SNAP:
            dis_f = min(max_discharge_kw, flex_f)
            need_kwh = (dis_f * dt_hours) / eta_d
            offset = min(replenish_kwh, need_kwh)
            replenish_kwh -= offset
            reserved_kwh += need_kwh - offset
            if reserved_kwh >= usable_capacity_kwh:
                return usable_capacity_kwh
    return min(reserved_kwh, usable_capacity_kwh)


def _compute_reserved_headroom_kwh(
    start_step: int,
    end_step: int,
    current_price: float,
    committed: list[float],
    forecast_load: list[float],
    forecast_pv: list[float],
    imbalance_prices: list[float],
    grid_min: float | None,
    grid_max: float | None,
    max_charge_kw: float,
    max_discharge_kw: float,
    eta_c: float,
    eta_d: float,
    dt_hours: float,
    usable_capacity_kwh: float,
) -> float:
    """Reserve BESS charge headroom for strictly higher-priced future surplus steps."""
    freed_kwh = 0.0
    reserved_room_kwh = 0.0
    for k in range(start_step, end_step):
        u_f = forecast_load[k] - forecast_pv[k]
        target_f = _clamp_grid_target(committed[k], grid_min, grid_max)
        flex_f = u_f - target_f
        if flex_f > 0.0:
            dis_f = min(max_discharge_kw, flex_f)
            freed_kwh += (dis_f * dt_hours) / eta_d
        elif flex_f < 0.0 and imbalance_prices[k] > current_price + _FLOAT_SNAP:
            chg_f = min(max_charge_kw, -flex_f)
            need_room = chg_f * dt_hours * eta_c
            offset = min(freed_kwh, need_room)
            freed_kwh -= offset
            reserved_room_kwh += need_room - offset
            if reserved_room_kwh >= usable_capacity_kwh:
                return usable_capacity_kwh
    return min(reserved_room_kwh, usable_capacity_kwh)


def run_rolling_horizon_dispatch(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute deterministic receding-horizon day-ahead to near-real-time dispatch.

    Dispatches BESS charge/discharge and PV curtailment step-by-step over an
    arbitrary horizon (e.g. 8,760 hourly steps or 35,040 15-min MTU steps) to
    track ``committed_schedule_kw`` while respecting SoC bounds, power limits,
    round-trip efficiency conservation, and hard grid import/export limits.

    Args:
        payload: Dict with ``committed_schedule_kw`` (kW, >0 import, <0 export),
            ``actual_load_kw`` (kW >= 0), ``actual_pv_kw`` (kW >= 0), optional
            ``forecast_load_kw`` / ``forecast_pv_kw`` (kW), ``timestep_minutes``
            (default 60), ``lookahead_steps`` (default 4), ``bess`` config dict,
            optional ``grid_import_limit_kw`` / ``grid_export_limit_kw`` (kW;
            0.0 enforces Befo zero-export), ``imbalance_price_eur_per_mwh``
            (scalar or series), ``retail_tariff_eur_per_mwh`` (scalar or series),
            and ``co2_kg_per_kwh`` (default 0.25).

    Returns:
        Dict with metadata, ``series`` (ADR 0001 grid-centric ``bess_power_kw``,
        ``net_grid_kw``, ``soc``, ``pv_curtailment_kw``, ``deviation_kw``, and
        uncontrolled baseline counterparts), and ``summary`` (energy, cost,
        CO2, ADR 0003 separated ``avoided_cost_eur`` / ``market_revenue_eur``,
        and constraint violation counts).
    """
    data = _require_dict(payload, "payload")

    committed = _require_float_series(
        data.get("committed_schedule_kw"), "committed_schedule_kw"
    )
    horizon = len(committed)
    actual_load = _require_float_series(
        data.get("actual_load_kw"),
        "actual_load_kw",
        expected_len=horizon,
        non_negative=True,
    )
    actual_pv = _require_float_series(
        data.get("actual_pv_kw"),
        "actual_pv_kw",
        expected_len=horizon,
        non_negative=True,
    )
    forecast_load = (
        actual_load
        if data.get("forecast_load_kw") is None
        else _require_float_series(
            data["forecast_load_kw"],
            "forecast_load_kw",
            expected_len=horizon,
            non_negative=True,
        )
    )
    forecast_pv = (
        actual_pv
        if data.get("forecast_pv_kw") is None
        else _require_float_series(
            data["forecast_pv_kw"],
            "forecast_pv_kw",
            expected_len=horizon,
            non_negative=True,
        )
    )

    timestep_minutes = _require_finite_float(
        data.get("timestep_minutes", _DEFAULT_TIMESTEP_MINUTES),
        "timestep_minutes",
        strictly_positive=True,
    )
    lookahead_steps = _require_int(
        data.get("lookahead_steps", _DEFAULT_LOOKAHEAD_STEPS),
        "lookahead_steps",
        min_value=1,
    )
    dt_hours = timestep_minutes / 60.0

    bess = _parse_bess_config(data.get("bess"))
    capacity_kwh = bess["capacity_kwh"]
    max_charge_kw = bess["max_charge_kw"]
    max_discharge_kw = bess["max_discharge_kw"]
    min_soc = bess["min_soc"]
    max_soc = bess["max_soc"]
    initial_soc = bess["initial_soc"]
    eta_c = bess["charge_efficiency"]
    eta_d = bess["discharge_efficiency"]

    raw_import_limit = data.get("grid_import_limit_kw")
    grid_max: float | None = (
        None
        if raw_import_limit is None
        else _require_finite_float(
            raw_import_limit, "grid_import_limit_kw", min_value=0.0
        )
    )
    raw_export_limit = data.get("grid_export_limit_kw")
    grid_min: float | None = (
        None
        if raw_export_limit is None
        else -_require_finite_float(
            raw_export_limit, "grid_export_limit_kw", min_value=0.0
        )
    )

    imbalance_prices = _resolve_scalar_or_series(
        data.get("imbalance_price_eur_per_mwh"),
        "imbalance_price_eur_per_mwh",
        horizon,
        _DEFAULT_IMBALANCE_PRICE_EUR_PER_MWH,
        non_negative=True,
    )
    retail_tariffs = _resolve_scalar_or_series(
        data.get("retail_tariff_eur_per_mwh"),
        "retail_tariff_eur_per_mwh",
        horizon,
        _DEFAULT_RETAIL_TARIFF_EUR_PER_MWH,
        non_negative=True,
    )
    co2_kg_per_kwh = _require_finite_float(
        data.get("co2_kg_per_kwh", _DEFAULT_CO2_KG_PER_KWH),
        "co2_kg_per_kwh",
        min_value=0.0,
    )

    # Pre-allocated step series
    net_grid_kw: list[float] = [0.0] * horizon
    bess_power_kw: list[float] = [0.0] * horizon
    soc_series: list[float] = [0.0] * horizon
    pv_curtailment_kw: list[float] = [0.0] * horizon
    deviation_kw: list[float] = [0.0] * horizon
    baseline_net_grid_kw: list[float] = [0.0] * horizon
    baseline_deviation_kw: list[float] = [0.0] * horizon

    e_min = capacity_kwh * min_soc
    e_max = capacity_kwh * max_soc
    usable_capacity_kwh = e_max - e_min
    initial_bess_energy_kwh = capacity_kwh * initial_soc
    bess_energy_kwh = initial_bess_energy_kwh
    has_bess = capacity_kwh > 0.0 and (max_charge_kw > 0.0 or max_discharge_kw > 0.0)

    # Accumulators
    total_load_kwh = 0.0
    total_pv_available_kwh = 0.0
    total_pv_curtailed_kwh = 0.0
    total_grid_import_kwh = 0.0
    total_grid_export_kwh = 0.0
    baseline_grid_import_kwh = 0.0
    baseline_grid_export_kwh = 0.0
    total_bess_charge_kwh = 0.0
    total_bess_discharge_kwh = 0.0
    total_deviation_kwh = 0.0
    baseline_total_deviation_kwh = 0.0
    imbalance_cost_eur = 0.0
    baseline_imbalance_cost_eur = 0.0
    retail_import_cost_eur = 0.0
    baseline_retail_import_cost_eur = 0.0
    full_grid_load_cost_eur = 0.0
    peak_import_kw = 0.0
    baseline_peak_import_kw = 0.0
    zero_export_violations = 0
    import_limit_violations = 0
    soc_violations = 0

    for t in range(horizon):
        load_t = actual_load[t]
        pv_t = actual_pv[t]
        comm_t = committed[t]
        imb_price_t = imbalance_prices[t]
        retail_t = retail_tariffs[t]

        u_t = load_t - pv_t
        base_dev_t = u_t - comm_t
        baseline_net_grid_kw[t] = u_t
        baseline_deviation_kw[t] = base_dev_t

        target_t = _clamp_grid_target(comm_t, grid_min, grid_max)
        needed_flex = u_t - target_t

        hard_up_kw = max(0.0, u_t - grid_max) if grid_max is not None else 0.0
        hard_down_kw = max(0.0, grid_min - u_t) if grid_min is not None else 0.0

        bess_p = 0.0
        curt_kw = 0.0

        if has_bess:
            phys_max_dis = min(
                max_discharge_kw,
                max(0.0, (bess_energy_kwh - e_min) * eta_d / dt_hours),
            )
            phys_max_chg = min(
                max_charge_kw,
                max(0.0, (e_max - bess_energy_kwh) / (eta_c * dt_hours)),
            )
        else:
            phys_max_dis = 0.0
            phys_max_chg = 0.0

        horizon_end = min(horizon, t + lookahead_steps)

        if needed_flex > 0.0:
            if phys_max_dis > 0.0:
                reserved_dis_kwh = (
                    _compute_reserved_discharge_kwh(
                        t + 1,
                        horizon_end,
                        imb_price_t,
                        committed,
                        forecast_load,
                        forecast_pv,
                        imbalance_prices,
                        grid_min,
                        grid_max,
                        max_charge_kw,
                        max_discharge_kw,
                        eta_c,
                        eta_d,
                        dt_hours,
                        usable_capacity_kwh,
                    )
                    if lookahead_steps > 1 and t + 1 < horizon_end
                    else 0.0
                )
                discretionary_e = max(0.0, (bess_energy_kwh - e_min) - reserved_dis_kwh)
                discretionary_max_dis = min(
                    phys_max_dis, (discretionary_e * eta_d) / dt_hours
                )
                mandatory_dis = min(phys_max_dis, hard_up_kw)
                bess_p = min(
                    phys_max_dis,
                    max(mandatory_dis, min(needed_flex, discretionary_max_dis)),
                )
        elif needed_flex < 0.0:
            down_needed = -needed_flex
            if phys_max_chg > 0.0:
                reserved_room_kwh = (
                    _compute_reserved_headroom_kwh(
                        t + 1,
                        horizon_end,
                        imb_price_t,
                        committed,
                        forecast_load,
                        forecast_pv,
                        imbalance_prices,
                        grid_min,
                        grid_max,
                        max_charge_kw,
                        max_discharge_kw,
                        eta_c,
                        eta_d,
                        dt_hours,
                        usable_capacity_kwh,
                    )
                    if lookahead_steps > 1 and t + 1 < horizon_end
                    else 0.0
                )
                discretionary_room = max(
                    0.0, (e_max - bess_energy_kwh) - reserved_room_kwh
                )
                discretionary_max_chg = min(
                    phys_max_chg, discretionary_room / (eta_c * dt_hours)
                )
                mandatory_chg = min(phys_max_chg, hard_down_kw)
                chg_kw = min(
                    phys_max_chg,
                    max(mandatory_chg, min(down_needed, discretionary_max_chg)),
                )
                bess_p = -chg_kw

            net_after_bess = u_t - bess_p
            mandatory_curt = (
                min(pv_t, max(0.0, grid_min - net_after_bess))
                if grid_min is not None
                else 0.0
            )
            net_after_mand = net_after_bess + mandatory_curt

            export_curt = 0.0
            if imb_price_t > 0.0:
                export_target = min(target_t, 0.0)
                if net_after_mand < export_target:
                    export_curt = export_target - net_after_mand

            net_after_exp = net_after_mand + export_curt
            import_curt = 0.0
            if imb_price_t > retail_t + _FLOAT_SNAP and net_after_exp < target_t:
                import_curt = target_t - net_after_exp

            curt_kw = min(pv_t, mandatory_curt + export_curt + import_curt)

        # Update BESS internal energy with exact round-trip efficiency
        if bess_p > 0.0:
            bess_energy_kwh -= (bess_p * dt_hours) / eta_d
            total_bess_discharge_kwh += bess_p * dt_hours
        elif bess_p < 0.0:
            bess_energy_kwh += (-bess_p) * dt_hours * eta_c
            total_bess_charge_kwh += (-bess_p) * dt_hours

        # Snap machine-epsilon drift to exact bounds without hiding violations
        if e_min - _FLOAT_SNAP <= bess_energy_kwh < e_min:
            bess_energy_kwh = e_min
        elif e_max < bess_energy_kwh <= e_max + _FLOAT_SNAP:
            bess_energy_kwh = e_max

        soc_t = bess_energy_kwh / capacity_kwh if capacity_kwh > 0.0 else initial_soc
        if capacity_kwh > 0.0 and (
            soc_t < min_soc - _TOLERANCE or soc_t > max_soc + _TOLERANCE
        ):
            soc_violations += 1

        net_t = u_t + curt_kw - bess_p
        dev_t = net_t - comm_t

        if grid_min is not None and net_t < grid_min - _TOLERANCE:
            zero_export_violations += 1
        if grid_max is not None and net_t > grid_max + _TOLERANCE:
            import_limit_violations += 1

        bess_power_kw[t] = 0.0 if bess_p == 0.0 else bess_p
        pv_curtailment_kw[t] = 0.0 if curt_kw == 0.0 else curt_kw
        net_grid_kw[t] = 0.0 if net_t == 0.0 else net_t
        soc_series[t] = soc_t
        deviation_kw[t] = 0.0 if dev_t == 0.0 else dev_t

        # Step energy & economic accumulators
        total_load_kwh += load_t * dt_hours
        total_pv_available_kwh += pv_t * dt_hours
        total_pv_curtailed_kwh += curt_kw * dt_hours

        imp_t = max(0.0, net_t)
        exp_t = max(0.0, -net_t)
        base_imp_t = max(0.0, u_t)
        base_exp_t = max(0.0, -u_t)

        total_grid_import_kwh += imp_t * dt_hours
        total_grid_export_kwh += exp_t * dt_hours
        baseline_grid_import_kwh += base_imp_t * dt_hours
        baseline_grid_export_kwh += base_exp_t * dt_hours

        if imp_t > peak_import_kw:
            peak_import_kw = imp_t
        if base_imp_t > baseline_peak_import_kw:
            baseline_peak_import_kw = base_imp_t

        abs_dev_kwh = abs(dev_t) * dt_hours
        abs_base_dev_kwh = abs(base_dev_t) * dt_hours
        total_deviation_kwh += abs_dev_kwh
        baseline_total_deviation_kwh += abs_base_dev_kwh

        imb_rate_kwh = imb_price_t / 1000.0
        retail_rate_kwh = retail_t / 1000.0
        imbalance_cost_eur += abs_dev_kwh * imb_rate_kwh
        baseline_imbalance_cost_eur += abs_base_dev_kwh * imb_rate_kwh
        retail_import_cost_eur += imp_t * dt_hours * retail_rate_kwh
        baseline_retail_import_cost_eur += base_imp_t * dt_hours * retail_rate_kwh
        full_grid_load_cost_eur += load_t * dt_hours * retail_rate_kwh

    expected_energy_change = (
        total_bess_charge_kwh * eta_c - total_bess_discharge_kwh / eta_d
    )
    actual_energy_change = bess_energy_kwh - initial_bess_energy_kwh
    bess_energy_balance_error_kwh = abs(actual_energy_change - expected_energy_change)

    deviation_reduction_pct = (
        (
            (baseline_total_deviation_kwh - total_deviation_kwh)
            / baseline_total_deviation_kwh
        )
        * 100.0
        if baseline_total_deviation_kwh > 0.0
        else 0.0
    )

    if total_pv_available_kwh > 0.0:
        pv_self_consumed = max(
            0.0,
            min(
                total_pv_available_kwh,
                total_pv_available_kwh - total_pv_curtailed_kwh - total_grid_export_kwh,
            ),
        )
        base_pv_self_consumed = max(
            0.0,
            min(
                total_pv_available_kwh,
                total_pv_available_kwh - baseline_grid_export_kwh,
            ),
        )
        self_consumption_pct = (pv_self_consumed / total_pv_available_kwh) * 100.0
        baseline_self_consumption_pct = (
            base_pv_self_consumed / total_pv_available_kwh
        ) * 100.0
    else:
        self_consumption_pct = 0.0
        baseline_self_consumption_pct = 0.0

    if total_load_kwh > 0.0:
        self_sufficiency_pct = max(
            0.0, min(100.0, (1.0 - total_grid_import_kwh / total_load_kwh) * 100.0)
        )
        baseline_self_sufficiency_pct = max(
            0.0, min(100.0, (1.0 - baseline_grid_import_kwh / total_load_kwh) * 100.0)
        )
    else:
        self_sufficiency_pct = 0.0
        baseline_self_sufficiency_pct = 0.0

    avoided_cost_eur = full_grid_load_cost_eur - retail_import_cost_eur
    baseline_avoided_cost_eur = (
        full_grid_load_cost_eur - baseline_retail_import_cost_eur
    )

    return {
        "horizon_steps": horizon,
        "timestep_minutes": timestep_minutes,
        "lookahead_steps": lookahead_steps,
        "series": {
            "net_grid_kw": net_grid_kw,
            "bess_power_kw": bess_power_kw,
            "soc": soc_series,
            "pv_curtailment_kw": pv_curtailment_kw,
            "deviation_kw": deviation_kw,
            "baseline_net_grid_kw": baseline_net_grid_kw,
            "baseline_deviation_kw": baseline_deviation_kw,
        },
        "summary": {
            "total_load_kwh": total_load_kwh,
            "total_pv_available_kwh": total_pv_available_kwh,
            "total_pv_curtailed_kwh": total_pv_curtailed_kwh,
            "total_grid_import_kwh": total_grid_import_kwh,
            "total_grid_export_kwh": total_grid_export_kwh,
            "baseline_grid_import_kwh": baseline_grid_import_kwh,
            "baseline_grid_export_kwh": baseline_grid_export_kwh,
            "total_bess_charge_kwh": total_bess_charge_kwh,
            "total_bess_discharge_kwh": total_bess_discharge_kwh,
            "initial_bess_energy_kwh": initial_bess_energy_kwh,
            "final_bess_energy_kwh": bess_energy_kwh,
            "bess_energy_balance_error_kwh": bess_energy_balance_error_kwh,
            "total_deviation_kwh": total_deviation_kwh,
            "baseline_total_deviation_kwh": baseline_total_deviation_kwh,
            "deviation_reduction_pct": deviation_reduction_pct,
            "imbalance_cost_eur": imbalance_cost_eur,
            "baseline_imbalance_cost_eur": baseline_imbalance_cost_eur,
            "imbalance_cost_delta_eur": imbalance_cost_eur
            - baseline_imbalance_cost_eur,
            "retail_import_cost_eur": retail_import_cost_eur,
            "baseline_retail_import_cost_eur": baseline_retail_import_cost_eur,
            "avoided_cost_eur": avoided_cost_eur,
            "baseline_avoided_cost_eur": baseline_avoided_cost_eur,
            "market_revenue_eur": 0.0,
            "self_consumption_pct": self_consumption_pct,
            "baseline_self_consumption_pct": baseline_self_consumption_pct,
            "self_sufficiency_pct": self_sufficiency_pct,
            "baseline_self_sufficiency_pct": baseline_self_sufficiency_pct,
            "peak_import_kw": peak_import_kw,
            "baseline_peak_import_kw": baseline_peak_import_kw,
            "co2_kg": total_grid_import_kwh * co2_kg_per_kwh,
            "baseline_co2_kg": baseline_grid_import_kwh * co2_kg_per_kwh,
            "zero_export_violations": zero_export_violations,
            "import_limit_violations": import_limit_violations,
            "soc_violations": soc_violations,
        },
    }


# ---------------------------------------------------------------------------
# 2. Canonical Reproducible Study Manifest
# ---------------------------------------------------------------------------
def build_study_manifest(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a canonical deterministic SHA-256 study manifest.

    Produces identical SHA-256 fingerprints for semantically identical inputs
    regardless of dictionary key insertion order, and changes fingerprint on
    any mutation to site config, dataset version/hash, algorithm ID/params,
    baseline ID, random seed, horizon length, or timestep resolution.

    Args:
        payload: Dict with ``site_config`` (dict) and/or ``site_hash`` (str),
            ``dataset_version`` (str), ``dataset_hash`` (str),
            ``algorithm_id`` (str), optional ``algorithm_params`` (dict),
            ``baseline_id`` (str), ``seed`` (int), ``horizon_steps`` (int >= 1),
            and ``timestep_minutes`` (float > 0).

    Returns:
        Canonical study manifest dict including ``manifest_version`` and
        ``study_fingerprint_sha256``.
    """
    data = _require_dict(payload, "payload")

    has_site_config = data.get("site_config") is not None
    has_site_hash = data.get("site_hash") is not None
    if not has_site_config and not has_site_hash:
        raise ValueError("Provide either 'site_config' or 'site_hash'.")

    if has_site_config:
        site_config = _require_dict(data["site_config"], "site_config")
        computed_site_hash = _sha256_canonical(site_config, "site_config")
        if has_site_hash:
            provided_site_hash = _require_non_empty_str(data["site_hash"], "site_hash")
            if provided_site_hash != computed_site_hash:
                raise ValueError("'site_hash' does not match SHA-256 of 'site_config'.")
        site_hash = computed_site_hash
    else:
        site_hash = _require_non_empty_str(data["site_hash"], "site_hash")

    dataset_version = _require_non_empty_str(
        data.get("dataset_version"), "dataset_version"
    )
    dataset_hash = _require_non_empty_str(data.get("dataset_hash"), "dataset_hash")
    algorithm_id = _require_non_empty_str(data.get("algorithm_id"), "algorithm_id")
    baseline_id = _require_non_empty_str(data.get("baseline_id"), "baseline_id")

    raw_params = data.get("algorithm_params", {})
    algorithm_params = _require_dict(raw_params, "algorithm_params")
    algorithm_params_hash = _sha256_canonical(algorithm_params, "algorithm_params")

    seed = _require_int(data.get("seed"), "seed")
    horizon_steps = _require_int(
        data.get("horizon_steps"), "horizon_steps", min_value=1
    )
    timestep_minutes = _require_finite_float(
        data.get("timestep_minutes"),
        "timestep_minutes",
        strictly_positive=True,
    )

    manifest_body: dict[str, Any] = {
        "manifest_version": _MANIFEST_VERSION,
        "site_hash": site_hash,
        "dataset_version": dataset_version,
        "dataset_hash": dataset_hash,
        "algorithm_id": algorithm_id,
        "algorithm_params_hash": algorithm_params_hash,
        "baseline_id": baseline_id,
        "seed": seed,
        "horizon_steps": horizon_steps,
        "timestep_minutes": timestep_minutes,
    }
    fingerprint = _sha256_canonical(manifest_body, "manifest")

    return {
        **manifest_body,
        "study_fingerprint_sha256": fingerprint,
    }


# ---------------------------------------------------------------------------
# 3. DigiRES O1-O5 Baseline-Delta KPI Scorecard (ADR 0003 Compliant)
# ---------------------------------------------------------------------------
def _validate_kpi_dict(raw: Any, name: str) -> dict[str, float]:
    kpi_dict = _require_dict(raw, name)
    validated: dict[str, float] = {}
    for key, val in kpi_dict.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"All keys in '{name}' must be non-empty strings.")
        if val is None:
            continue
        validated[key] = _require_finite_float(val, f"{name}.{key}")
    return validated


def _lookup_metric(
    kpis: dict[str, float],
    aliases: tuple[str, ...],
) -> float | None:
    for alias in aliases:
        if alias in kpis:
            return kpis[alias]
    return None


def _compute_delta_entry(
    candidate_val: float | None,
    baseline_val: float | None,
) -> dict[str, float | None]:
    if candidate_val is None or baseline_val is None:
        return {
            "candidate": candidate_val,
            "baseline": baseline_val,
            "delta_abs": None,
            "delta_pct": None,
        }
    delta_abs = candidate_val - baseline_val
    delta_pct: float | None = (
        (delta_abs / abs(baseline_val)) * 100.0 if baseline_val != 0.0 else None
    )
    return {
        "candidate": candidate_val,
        "baseline": baseline_val,
        "delta_abs": 0.0 if delta_abs == 0.0 else delta_abs,
        "delta_pct": None
        if delta_pct is None
        else (0.0 if delta_pct == 0.0 else delta_pct),
    }


def compute_digires_baseline_delta_scorecard(
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate DigiRES O1-O5 KPIs as explicit deltas against a baseline scenario.

    Strictly separates gross flexibility market revenue (``market_revenue_eur``)
    from behind-the-meter retail bill savings (``avoided_cost_eur``) per ADR 0003,
    and handles zero-baseline denominators safely without ``ZeroDivisionError``.

    Args:
        payload: Dict with ``candidate`` KPI dict, ``baseline`` KPI dict, and
            optional ``targets`` dict overriding any default O1-O5 percentage
            delta thresholds.

    Returns:
        Scorecard dict containing ``objectives`` (with per-objective ``met:
        bool | None``), ``revenue_streams`` (ADR 0003 separation), ``metrics``,
        ``targets_met_count``, ``targets_evaluated_count``, and
        ``all_evaluated_targets_met``.
    """
    data = _require_dict(payload, "payload")
    candidate = _validate_kpi_dict(data.get("candidate"), "candidate")
    baseline = _validate_kpi_dict(data.get("baseline"), "baseline")

    targets = dict(_DEFAULT_DIGIRES_TARGETS)
    raw_targets = data.get("targets")
    if raw_targets is not None:
        overrides = _require_dict(raw_targets, "targets")
        for key, val in overrides.items():
            if key not in _DEFAULT_DIGIRES_TARGETS:
                raise ValueError(
                    f"Unknown target key '{key}'. Expected one of "
                    f"{sorted(_DEFAULT_DIGIRES_TARGETS)}."
                )
            targets[key] = _require_finite_float(val, f"targets.{key}")

    metrics: dict[str, dict[str, float | None]] = {}
    objectives: dict[str, dict[str, Any]] = {}
    targets_met_count = 0
    targets_evaluated_count = 0

    for target_key, (
        obj_code,
        canonical_kpi,
        aliases,
        direction,
    ) in _OBJECTIVE_SPECS.items():
        cand_val = _lookup_metric(candidate, aliases)
        base_val = _lookup_metric(baseline, aliases)
        entry = _compute_delta_entry(cand_val, base_val)
        metrics[canonical_kpi] = entry

        threshold = targets[target_key]
        delta_pct = entry["delta_pct"]
        met: bool | None
        if delta_pct is None:
            met = None
        else:
            targets_evaluated_count += 1
            if direction == "lower_is_better":
                met = delta_pct <= threshold + _FLOAT_SNAP
            else:
                met = delta_pct >= threshold - _FLOAT_SNAP
            if met:
                targets_met_count += 1

        objectives[target_key] = {
            "objective": obj_code,
            "metric": canonical_kpi,
            "direction": direction,
            "target_delta_pct": threshold,
            **entry,
            "met": met,
        }

    for canonical_kpi, aliases in _EXTRA_STANDARD_METRICS:
        cand_val = _lookup_metric(candidate, aliases)
        base_val = _lookup_metric(baseline, aliases)
        metrics[canonical_kpi] = _compute_delta_entry(cand_val, base_val)

    # Include any additional shared custom KPI keys transparently
    handled_aliases: set[str] = set()
    for _, _, aliases, _ in _OBJECTIVE_SPECS.values():
        handled_aliases.update(aliases)
    for _, aliases in _EXTRA_STANDARD_METRICS:
        handled_aliases.update(aliases)
    for key in sorted(set(candidate.keys()) | set(baseline.keys())):
        if key not in handled_aliases and key not in metrics:
            metrics[key] = _compute_delta_entry(candidate.get(key), baseline.get(key))

    return {
        "objectives": objectives,
        "revenue_streams": {
            "market_revenue_eur": metrics["market_revenue_eur"],
            "avoided_cost_eur": metrics["avoided_cost_eur"],
            "streams_separated": True,
        },
        "metrics": metrics,
        "targets_met_count": targets_met_count,
        "targets_evaluated_count": targets_evaluated_count,
        "all_evaluated_targets_met": (
            targets_evaluated_count > 0 and targets_met_count == targets_evaluated_count
        ),
    }
