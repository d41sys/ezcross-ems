"""IEEE 1547 / EN 50549 microgrid islanding survivability and N-1 reserve engine.

Provides pure, deterministic calculation functions for grid-outage islanding
survivability, sliding-window annual outage sweeps, instantaneous N-0 / N-1
spinning and grid-forming reserve adequacy, and unified resilience assessment.

Strict purity:
- Python standard library only (``__future__``, ``math``, ``collections.abc``, ``typing``).
- Zero DB, ORM, FastAPI, Pydantic, NumPy, or I/O dependencies.
- Plain ``dict`` in / ``dict`` out public API with complete strict type hints.
- All summations use ``math.fsum``; conservation checks use scaled ``math.isclose``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants & defaults
# ---------------------------------------------------------------------------
_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_VOLL_EUR_PER_KWH: float = 10.0
_DEFAULT_BESS_INITIAL_SOC: float = 0.5
_DEFAULT_BESS_MIN_SOC: float = 0.1
_DEFAULT_BESS_MAX_SOC: float = 0.95
_DEFAULT_BESS_EFFICIENCY: float = 0.95
_DEFAULT_GEN_KWH_PER_LITER: float = 3.5
_DEFAULT_MIN_SPINNING_RESERVE_PCT: float = 10.0
_DEFAULT_MIN_GRID_FORMING_UNITS: int = 1
_DEFAULT_SWEEP_STRIDE: int = 1
_DEFAULT_MIN_SWEEP_SURVIVAL_PCT: float = 95.0
_DEFAULT_MIN_PARTIAL_SERVED_PCT: float = 80.0

_UNSERVED_TOL_KW: float = 1e-9
_REL_TOL: float = 1e-9
_ABS_TOL: float = 1e-12

_ALLOWED_ASSET_KINDS: frozenset[str] = frozenset({"bess", "chp", "generator", "pv"})
_DISPATCHABLE_ASSET_KINDS: frozenset[str] = frozenset({"bess", "chp", "generator"})
_SHARED_ORCHESTRATOR_KEYS: tuple[str, ...] = (
    "bess",
    "generator",
    "voll_eur_per_kwh",
    "dt_hours",
)


# ---------------------------------------------------------------------------
# Internal validation & numerical helpers
# ---------------------------------------------------------------------------
def _is_close(a: float, b: float, *, scale: float = 1.0) -> bool:
    """Scaled floating-point equality check for multi-horizon conservation."""
    effective_scale = max(1.0, abs(scale), abs(a), abs(b))
    return math.isclose(
        a,
        b,
        rel_tol=_REL_TOL,
        abs_tol=_ABS_TOL * effective_scale,
    )


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if min_value is not None:
        if strict_min and result <= min_value:
            raise ValueError(f"{name} must be > {min_value}")
        if not strict_min and result < min_value:
            raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and result > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    return result


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _require_float_series(
    value: Any,
    name: str,
    *,
    min_value: float = 0.0,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Sequence
    ):
        raise ValueError(f"{name} must be a non-empty sequence of numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    return [
        _require_finite_float(item, f"{name}[{idx}]", min_value=min_value)
        for idx, item in enumerate(value)
    ]


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Linear-interpolated percentile (NIST/R-7) on a pre-sorted non-empty list."""
    n = len(sorted_values)
    if n == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (n - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return sorted_values[lo]
    frac = rank - lo
    return math.fsum(
        [sorted_values[lo], frac * (sorted_values[hi] - sorted_values[lo])]
    )


# ---------------------------------------------------------------------------
# Config parsers (pure dict -> validated internal dict)
# ---------------------------------------------------------------------------
def _parse_bess_config(raw: Any) -> dict[str, float] | None:
    if raw is None:
        return None
    cfg = _require_mapping(raw, "bess")
    if "capacity_kwh" not in cfg:
        raise ValueError("bess.capacity_kwh is required")
    capacity_kwh = _require_finite_float(
        cfg["capacity_kwh"], "bess.capacity_kwh", min_value=0.0
    )
    initial_soc = _require_finite_float(
        cfg.get("initial_soc", _DEFAULT_BESS_INITIAL_SOC),
        "bess.initial_soc",
        min_value=0.0,
        max_value=1.0,
    )
    min_soc = _require_finite_float(
        cfg.get("min_soc", _DEFAULT_BESS_MIN_SOC),
        "bess.min_soc",
        min_value=0.0,
        max_value=1.0,
    )
    max_soc = _require_finite_float(
        cfg.get("max_soc", _DEFAULT_BESS_MAX_SOC),
        "bess.max_soc",
        min_value=0.0,
        max_value=1.0,
    )
    if min_soc > max_soc:
        raise ValueError("bess.min_soc must be <= bess.max_soc")
    max_charge_kw = _require_finite_float(
        cfg.get("max_charge_kw", capacity_kwh),
        "bess.max_charge_kw",
        min_value=0.0,
    )
    max_discharge_kw = _require_finite_float(
        cfg.get("max_discharge_kw", capacity_kwh),
        "bess.max_discharge_kw",
        min_value=0.0,
    )
    charge_efficiency = _require_finite_float(
        cfg.get("charge_efficiency", _DEFAULT_BESS_EFFICIENCY),
        "bess.charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    discharge_efficiency = _require_finite_float(
        cfg.get("discharge_efficiency", _DEFAULT_BESS_EFFICIENCY),
        "bess.discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    return {
        "capacity_kwh": capacity_kwh,
        "initial_soc": initial_soc,
        "min_soc": min_soc,
        "max_soc": max_soc,
        "max_charge_kw": max_charge_kw,
        "max_discharge_kw": max_discharge_kw,
        "charge_efficiency": charge_efficiency,
        "discharge_efficiency": discharge_efficiency,
    }


def _parse_generator_config(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    cfg = _require_mapping(raw, "generator")
    if "rated_kw" not in cfg:
        raise ValueError("generator.rated_kw is required")
    rated_kw = _require_finite_float(
        cfg["rated_kw"], "generator.rated_kw", min_value=0.0
    )
    min_load_kw = _require_finite_float(
        cfg.get("min_load_kw", 0.0), "generator.min_load_kw", min_value=0.0
    )
    if min_load_kw > rated_kw:
        raise ValueError("generator.min_load_kw must be <= generator.rated_kw")

    raw_kwh_e = cfg.get("fuel_reserve_kwh_e")
    raw_liters = cfg.get("fuel_reserve_liters")
    if raw_kwh_e is not None and raw_liters is not None:
        raise ValueError(
            "Specify either generator.fuel_reserve_kwh_e or "
            "generator.fuel_reserve_liters, not both"
        )

    fuel_reserve_kwh_e: float | None = None
    if raw_kwh_e is not None:
        fuel_reserve_kwh_e = _require_finite_float(
            raw_kwh_e, "generator.fuel_reserve_kwh_e", min_value=0.0
        )
    elif raw_liters is not None:
        liters = _require_finite_float(
            raw_liters, "generator.fuel_reserve_liters", min_value=0.0
        )
        kwh_per_liter = _require_finite_float(
            cfg.get("kwh_per_liter", _DEFAULT_GEN_KWH_PER_LITER),
            "generator.kwh_per_liter",
            min_value=0.0,
            strict_min=True,
        )
        fuel_reserve_kwh_e = liters * kwh_per_liter

    return {
        "rated_kw": rated_kw,
        "min_load_kw": min_load_kw,
        "fuel_reserve_kwh_e": fuel_reserve_kwh_e,
    }


# ---------------------------------------------------------------------------
# Core islanding simulator (shared by single-run and annual sweep)
# ---------------------------------------------------------------------------
def _run_islanding_core(
    *,
    critical_load_kw: list[float],
    pv_available_kw: list[float],
    dt_hours: float,
    bess: dict[str, float] | None,
    generator: dict[str, Any] | None,
    voll_eur_per_kwh: float,
    include_timeseries: bool,
    start_step: int = 0,
    num_steps: int | None = None,
    wrap_around: bool = False,
) -> dict[str, Any]:
    horizon = len(critical_load_kw)
    steps = horizon if num_steps is None else num_steps

    # BESS state
    has_bess = bess is not None
    bess_capacity_kwh = bess["capacity_kwh"] if bess is not None else 0.0
    bess_min_kwh = bess_capacity_kwh * bess["min_soc"] if bess is not None else 0.0
    bess_max_kwh = bess_capacity_kwh * bess["max_soc"] if bess is not None else 0.0
    bess_initial_kwh = (
        bess_capacity_kwh * bess["initial_soc"] if bess is not None else 0.0
    )
    bess_stored_kwh = bess_initial_kwh
    bess_max_charge_kw = bess["max_charge_kw"] if bess is not None else 0.0
    bess_max_discharge_kw = bess["max_discharge_kw"] if bess is not None else 0.0
    bess_eta_c = bess["charge_efficiency"] if bess is not None else 1.0
    bess_eta_d = bess["discharge_efficiency"] if bess is not None else 1.0

    # Generator state
    has_gen = generator is not None
    gen_rated_kw: float = float(generator["rated_kw"]) if generator is not None else 0.0
    gen_min_load_kw: float = (
        float(generator["min_load_kw"]) if generator is not None else 0.0
    )
    gen_initial_fuel_kwh: float | None = (
        generator["fuel_reserve_kwh_e"] if generator is not None else None
    )
    gen_fuel_remaining_kwh: float | None = gen_initial_fuel_kwh

    # Per-step energy accumulators (summed via math.fsum at the end)
    critical_kwh_steps: list[float] = []
    pv_avail_kwh_steps: list[float] = []
    pv_to_load_kwh_steps: list[float] = []
    pv_curtailed_kwh_steps: list[float] = []
    bess_charged_kwh_steps: list[float] = []
    bess_discharged_kwh_steps: list[float] = []
    gen_total_kwh_steps: list[float] = []
    gen_to_load_kwh_steps: list[float] = []
    gen_excess_kwh_steps: list[float] = []
    served_kwh_steps: list[float] = []
    unserved_kwh_steps: list[float] = []

    unserved_kw_series: list[float] = []
    soc_series: list[float] = []

    still_surviving = True
    survived_steps = 0

    for offset in range(steps):
        idx = (start_step + offset) % horizon if wrap_around else start_step + offset
        load_kw = critical_load_kw[idx]
        pv_kw = pv_available_kw[idx]

        # 1. PV serves critical load directly
        pv_to_load_kw = min(load_kw, pv_kw)
        surplus_pv_kw = pv_kw - pv_to_load_kw
        deficit_kw = load_kw - pv_to_load_kw

        # 2. Surplus PV charges BESS; remainder curtailed
        charge_kw = 0.0
        if (
            has_bess
            and surplus_pv_kw > 0.0
            and bess_capacity_kwh > 0.0
            and bess_max_charge_kw > 0.0
        ):
            headroom_kwh = max(0.0, bess_max_kwh - bess_stored_kwh)
            if headroom_kwh > 0.0:
                max_ac_charge_kw = headroom_kwh / (dt_hours * bess_eta_c)
                charge_kw = min(surplus_pv_kw, bess_max_charge_kw, max_ac_charge_kw)
                stored_in_kwh = charge_kw * dt_hours * bess_eta_c
                if stored_in_kwh >= headroom_kwh:
                    stored_in_kwh = headroom_kwh
                    charge_kw = stored_in_kwh / (dt_hours * bess_eta_c)
                    bess_stored_kwh = bess_max_kwh
                else:
                    bess_stored_kwh += stored_in_kwh
        pv_curtailed_kw = max(0.0, surplus_pv_kw - charge_kw)

        # 3. Deficit served by BESS discharge
        discharge_kw = 0.0
        if (
            has_bess
            and deficit_kw > 0.0
            and bess_capacity_kwh > 0.0
            and bess_max_discharge_kw > 0.0
        ):
            avail_stored_kwh = max(0.0, bess_stored_kwh - bess_min_kwh)
            if avail_stored_kwh > 0.0:
                max_ac_discharge_kw = avail_stored_kwh * bess_eta_d / dt_hours
                discharge_kw = min(
                    deficit_kw, bess_max_discharge_kw, max_ac_discharge_kw
                )
                stored_out_kwh = (discharge_kw * dt_hours) / bess_eta_d
                if stored_out_kwh >= avail_stored_kwh:
                    stored_out_kwh = avail_stored_kwh
                    discharge_kw = (stored_out_kwh * bess_eta_d) / dt_hours
                    bess_stored_kwh = bess_min_kwh
                else:
                    bess_stored_kwh -= stored_out_kwh
        remaining_deficit_kw = max(0.0, deficit_kw - discharge_kw)

        # 4. Remaining deficit served by backup generator / CHP
        gen_output_kw = 0.0
        gen_to_load_kw = 0.0
        gen_excess_kw = 0.0
        if has_gen and remaining_deficit_kw > 0.0 and gen_rated_kw > 0.0:
            if gen_fuel_remaining_kwh is not None:
                avail_gen_kw = min(gen_rated_kw, gen_fuel_remaining_kwh / dt_hours)
            else:
                avail_gen_kw = gen_rated_kw

            if (
                avail_gen_kw > 0.0
                and avail_gen_kw + _ABS_TOL * max(1.0, gen_min_load_kw)
                >= gen_min_load_kw
            ):
                target_gen_kw = max(remaining_deficit_kw, gen_min_load_kw)
                gen_output_kw = min(target_gen_kw, avail_gen_kw)
                gen_to_load_kw = min(remaining_deficit_kw, gen_output_kw)
                gen_excess_kw = max(0.0, gen_output_kw - gen_to_load_kw)

                if gen_fuel_remaining_kwh is not None:
                    fuel_used_kwh = gen_output_kw * dt_hours
                    if fuel_used_kwh >= gen_fuel_remaining_kwh:
                        fuel_used_kwh = gen_fuel_remaining_kwh
                        gen_output_kw = fuel_used_kwh / dt_hours
                        gen_to_load_kw = min(remaining_deficit_kw, gen_output_kw)
                        gen_excess_kw = max(0.0, gen_output_kw - gen_to_load_kw)
                        gen_fuel_remaining_kwh = 0.0
                    else:
                        gen_fuel_remaining_kwh -= fuel_used_kwh

        # 5. Residual unserved load
        unserved_step_kw = max(0.0, remaining_deficit_kw - gen_to_load_kw)
        served_step_kw = math.fsum([pv_to_load_kw, discharge_kw, gen_to_load_kw])

        if still_surviving:
            if unserved_step_kw > _UNSERVED_TOL_KW * max(1.0, load_kw):
                still_surviving = False
            else:
                survived_steps += 1

        critical_kwh_steps.append(load_kw * dt_hours)
        pv_avail_kwh_steps.append(pv_kw * dt_hours)
        pv_to_load_kwh_steps.append(pv_to_load_kw * dt_hours)
        pv_curtailed_kwh_steps.append(pv_curtailed_kw * dt_hours)
        bess_charged_kwh_steps.append(charge_kw * dt_hours)
        bess_discharged_kwh_steps.append(discharge_kw * dt_hours)
        gen_total_kwh_steps.append(gen_output_kw * dt_hours)
        gen_to_load_kwh_steps.append(gen_to_load_kw * dt_hours)
        gen_excess_kwh_steps.append(gen_excess_kw * dt_hours)
        served_kwh_steps.append(served_step_kw * dt_hours)
        unserved_kwh_steps.append(unserved_step_kw * dt_hours)

        if include_timeseries:
            unserved_kw_series.append(unserved_step_kw)
            if has_bess:
                soc_val = (
                    bess_stored_kwh / bess_capacity_kwh
                    if bess_capacity_kwh > 0.0
                    else bess["initial_soc"]  # type: ignore[index]
                )
                soc_series.append(soc_val)

    # Exact math.fsum aggregations
    total_critical_kwh = math.fsum(critical_kwh_steps)
    total_pv_available_kwh = math.fsum(pv_avail_kwh_steps)
    pv_to_load_kwh = math.fsum(pv_to_load_kwh_steps)
    pv_curtailed_kwh = math.fsum(pv_curtailed_kwh_steps)
    bess_charged_kwh = math.fsum(bess_charged_kwh_steps)
    bess_discharged_kwh = math.fsum(bess_discharged_kwh_steps)
    generator_kwh = math.fsum(gen_total_kwh_steps)
    generator_to_load_kwh = math.fsum(gen_to_load_kwh_steps)
    generator_excess_kwh = math.fsum(gen_excess_kwh_steps)
    served_kwh = math.fsum(served_kwh_steps)
    unserved_energy_kwh = math.fsum(unserved_kwh_steps)

    outage_duration_hours = steps * dt_hours
    hours_survived = survived_steps * dt_hours
    survived_full_outage = survived_steps == steps

    if total_critical_kwh > 0.0:
        critical_load_served_pct = min(
            100.0, max(0.0, 100.0 * served_kwh / total_critical_kwh)
        )
    else:
        critical_load_served_pct = 100.0

    voll_avoided_eur = served_kwh * voll_eur_per_kwh
    voll_cost_eur = unserved_energy_kwh * voll_eur_per_kwh

    # Conservation closures
    load_balance_error_kwh = abs(
        math.fsum([served_kwh, unserved_energy_kwh, -total_critical_kwh])
    )
    load_balance_closed = _is_close(
        math.fsum([served_kwh, unserved_energy_kwh]),
        total_critical_kwh,
        scale=total_critical_kwh,
    )
    supply_balance_closed = _is_close(
        math.fsum([pv_to_load_kwh, bess_discharged_kwh, generator_to_load_kwh]),
        served_kwh,
        scale=max(served_kwh, total_critical_kwh),
    )
    pv_balance_closed = _is_close(
        math.fsum([pv_to_load_kwh, bess_charged_kwh, pv_curtailed_kwh]),
        total_pv_available_kwh,
        scale=total_pv_available_kwh,
    )
    gen_balance_closed = _is_close(
        math.fsum([generator_to_load_kwh, generator_excess_kwh]),
        generator_kwh,
        scale=generator_kwh,
    )

    if has_bess:
        bess_charge_losses_kwh = bess_charged_kwh * (1.0 - bess_eta_c)
        bess_discharge_losses_kwh = bess_discharged_kwh * (1.0 / bess_eta_d - 1.0)
        bess_losses_kwh = math.fsum([bess_charge_losses_kwh, bess_discharge_losses_kwh])
        expected_final_stored_kwh = math.fsum(
            [
                bess_initial_kwh,
                bess_charged_kwh * bess_eta_c,
                -(bess_discharged_kwh / bess_eta_d),
            ]
        )
        bess_balance_closed = _is_close(
            expected_final_stored_kwh,
            bess_stored_kwh,
            scale=max(bess_capacity_kwh, bess_charged_kwh, bess_discharged_kwh),
        )
        final_soc: float | None = (
            bess_stored_kwh / bess_capacity_kwh
            if bess_capacity_kwh > 0.0
            else bess["initial_soc"]  # type: ignore[index]
        )
    else:
        bess_losses_kwh = 0.0
        bess_balance_closed = True
        final_soc = None

    if gen_initial_fuel_kwh is not None and gen_fuel_remaining_kwh is not None:
        fuel_balance_closed = _is_close(
            math.fsum([gen_initial_fuel_kwh, -generator_kwh]),
            gen_fuel_remaining_kwh,
            scale=gen_initial_fuel_kwh,
        )
        fuel_exhausted = gen_fuel_remaining_kwh <= _ABS_TOL * max(
            1.0, gen_initial_fuel_kwh
        )
    else:
        fuel_balance_closed = True
        fuel_exhausted = False

    energy_balance_closed = (
        load_balance_closed
        and supply_balance_closed
        and pv_balance_closed
        and gen_balance_closed
        and bess_balance_closed
        and fuel_balance_closed
    )

    result: dict[str, Any] = {
        "outage_duration_hours": outage_duration_hours,
        "dt_hours": dt_hours,
        "steps": steps,
        "hours_survived": hours_survived,
        "survived_full_outage": survived_full_outage,
        "critical_load_served_pct": critical_load_served_pct,
        "total_critical_kwh": total_critical_kwh,
        "served_kwh": served_kwh,
        "unserved_energy_kwh": unserved_energy_kwh,
        "total_pv_available_kwh": total_pv_available_kwh,
        "pv_to_load_kwh": pv_to_load_kwh,
        "pv_curtailed_kwh": pv_curtailed_kwh,
        "bess_charged_kwh": bess_charged_kwh,
        "bess_discharged_kwh": bess_discharged_kwh,
        "bess_losses_kwh": bess_losses_kwh,
        "final_soc": final_soc,
        "generator_kwh": generator_kwh,
        "generator_to_load_kwh": generator_to_load_kwh,
        "generator_excess_kwh": generator_excess_kwh,
        "fuel_remaining_kwh_e": gen_fuel_remaining_kwh,
        "fuel_exhausted": fuel_exhausted,
        "voll_eur_per_kwh": voll_eur_per_kwh,
        "voll_avoided_eur": voll_avoided_eur,
        "voll_cost_eur": voll_cost_eur,
        "energy_conservation_error_kwh": load_balance_error_kwh,
        "bess_balance_closed": bess_balance_closed,
        "fuel_balance_closed": fuel_balance_closed,
        "energy_balance_closed": energy_balance_closed,
    }
    if include_timeseries:
        result["unserved_kw"] = unserved_kw_series
        result["soc_trace"] = soc_series
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def simulate_islanding_outage(payload: dict[str, Any]) -> dict[str, Any]:
    """Simulate an islanded microgrid across a multi-step grid outage window.

    Dispatch priority at every step:
    1. Available PV serves critical load directly.
    2. Surplus PV charges BESS within ``max_soc``, ``max_charge_kw``, and
       ``charge_efficiency``; remaining surplus is curtailed.
    3. Load deficit is served by BESS discharge within ``min_soc``,
       ``max_discharge_kw``, and ``discharge_efficiency``.
    4. Remaining deficit is served by backup generator/CHP within ``rated_kw``,
       ``min_load_kw``, and fuel reserve (``fuel_reserve_kwh_e`` or
       ``fuel_reserve_liters`` * ``kwh_per_liter``).
    5. Residual deficit is recorded as ``unserved_kw[t]``.

    Args:
        payload: Dict with ``critical_load_kw`` (kW sequence), optional
            ``pv_available_kw`` (kW sequence), ``dt_hours`` (h, default 1.0),
            optional ``bess`` config, optional ``generator`` config, optional
            ``voll_eur_per_kwh`` (EUR/kWh, default 10.0), and optional
            ``include_timeseries`` (bool, default True).

    Returns:
        Dict with survivability KPIs, energy totals (kWh), VOLL economics (EUR),
        energy/BESS/fuel conservation flags, and optional per-step traces.
    """
    data = _require_mapping(payload, "payload")
    if "critical_load_kw" not in data:
        raise ValueError("critical_load_kw is required")
    critical_load_kw = _require_float_series(
        data["critical_load_kw"], "critical_load_kw", min_value=0.0
    )

    if data.get("pv_available_kw") is not None:
        pv_available_kw = _require_float_series(
            data["pv_available_kw"], "pv_available_kw", min_value=0.0
        )
        if len(pv_available_kw) != len(critical_load_kw):
            raise ValueError(
                "pv_available_kw must have the same length as critical_load_kw"
            )
    else:
        pv_available_kw = [0.0] * len(critical_load_kw)

    dt_hours = _require_finite_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        min_value=0.0,
        strict_min=True,
    )
    voll_eur_per_kwh = _require_finite_float(
        data.get("voll_eur_per_kwh", _DEFAULT_VOLL_EUR_PER_KWH),
        "voll_eur_per_kwh",
        min_value=0.0,
    )
    include_timeseries = _require_bool(
        data.get("include_timeseries", True), "include_timeseries"
    )
    bess_cfg = _parse_bess_config(data.get("bess"))
    gen_cfg = _parse_generator_config(data.get("generator"))

    return _run_islanding_core(
        critical_load_kw=critical_load_kw,
        pv_available_kw=pv_available_kw,
        dt_hours=dt_hours,
        bess=bess_cfg,
        generator=gen_cfg,
        voll_eur_per_kwh=voll_eur_per_kwh,
        include_timeseries=include_timeseries,
    )


def evaluate_outage_survivability_sweep(payload: dict[str, Any]) -> dict[str, Any]:
    """Sweep outage start indices across a multi-day or annual load/PV profile.

    Args:
        payload: Dict with ``critical_load_kw`` (kW sequence), optional
            ``pv_available_kw`` (kW sequence), ``outage_duration_hours`` (h > 0),
            optional ``dt_hours`` (h, default 1.0), optional ``stride`` (int >= 1,
            default 1), optional ``wrap_around`` (bool, default False), optional
            ``bess`` config, optional ``generator`` config, and optional
            ``voll_eur_per_kwh`` (EUR/kWh, default 10.0).

    Returns:
        Dict with ``windows_evaluated``, ``survived_count``,
        ``survival_probability_pct``, ``mean_hours_survived``,
        ``p10_hours_survived``, ``p50_hours_survived``, ``p90_hours_survived``,
        ``worst_start_step``, ``worst_unserved_kwh``, and
        ``expected_voll_avoided_eur``.
    """
    data = _require_mapping(payload, "payload")
    if "critical_load_kw" not in data:
        raise ValueError("critical_load_kw is required")
    critical_load_kw = _require_float_series(
        data["critical_load_kw"], "critical_load_kw", min_value=0.0
    )

    if data.get("pv_available_kw") is not None:
        pv_available_kw = _require_float_series(
            data["pv_available_kw"], "pv_available_kw", min_value=0.0
        )
        if len(pv_available_kw) != len(critical_load_kw):
            raise ValueError(
                "pv_available_kw must have the same length as critical_load_kw"
            )
    else:
        pv_available_kw = [0.0] * len(critical_load_kw)

    dt_hours = _require_finite_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        min_value=0.0,
        strict_min=True,
    )
    if "outage_duration_hours" not in data:
        raise ValueError("outage_duration_hours is required")
    outage_duration_hours = _require_finite_float(
        data["outage_duration_hours"],
        "outage_duration_hours",
        min_value=0.0,
        strict_min=True,
    )
    raw_steps = outage_duration_hours / dt_hours
    outage_steps = round(raw_steps)
    if outage_steps < 1 or not math.isclose(
        raw_steps, float(outage_steps), rel_tol=_REL_TOL, abs_tol=_REL_TOL
    ):
        raise ValueError(
            "outage_duration_hours must be a positive integer multiple of dt_hours"
        )

    horizon = len(critical_load_kw)
    if outage_steps > horizon:
        raise ValueError(
            f"outage_steps ({outage_steps}) exceeds profile length ({horizon})"
        )

    stride = _require_int(
        data.get("stride", _DEFAULT_SWEEP_STRIDE), "stride", min_value=1
    )
    wrap_around = _require_bool(data.get("wrap_around", False), "wrap_around")
    voll_eur_per_kwh = _require_finite_float(
        data.get("voll_eur_per_kwh", _DEFAULT_VOLL_EUR_PER_KWH),
        "voll_eur_per_kwh",
        min_value=0.0,
    )
    bess_cfg = _parse_bess_config(data.get("bess"))
    gen_cfg = _parse_generator_config(data.get("generator"))

    max_start_exclusive = horizon if wrap_around else horizon - outage_steps + 1
    start_indices = list(range(0, max_start_exclusive, stride))

    hours_list: list[float] = []
    unserved_list: list[float] = []
    voll_avoided_list: list[float] = []
    voll_cost_list: list[float] = []
    survived_count = 0
    all_balances_closed = True

    worst_start_step = start_indices[0]
    worst_unserved_kwh = -1.0
    worst_hours_survived = float("inf")

    for start_step in start_indices:
        sim = _run_islanding_core(
            critical_load_kw=critical_load_kw,
            pv_available_kw=pv_available_kw,
            dt_hours=dt_hours,
            bess=bess_cfg,
            generator=gen_cfg,
            voll_eur_per_kwh=voll_eur_per_kwh,
            include_timeseries=False,
            start_step=start_step,
            num_steps=outage_steps,
            wrap_around=wrap_around,
        )
        hours_val = float(sim["hours_survived"])
        unserved_val = float(sim["unserved_energy_kwh"])
        voll_avoided_val = float(sim["voll_avoided_eur"])
        voll_cost_val = float(sim["voll_cost_eur"])

        hours_list.append(hours_val)
        unserved_list.append(unserved_val)
        voll_avoided_list.append(voll_avoided_val)
        voll_cost_list.append(voll_cost_val)

        if bool(sim["survived_full_outage"]):
            survived_count += 1
        all_balances_closed = all_balances_closed and bool(sim["energy_balance_closed"])

        window_scale = max(
            1.0,
            unserved_val,
            max(0.0, worst_unserved_kwh),
            float(sim["total_critical_kwh"]),
        )
        if worst_unserved_kwh < 0.0:
            is_worse = True
        elif _is_close(unserved_val, worst_unserved_kwh, scale=window_scale):
            is_worse = hours_val < worst_hours_survived - _ABS_TOL * max(
                1.0, hours_val, worst_hours_survived
            )
        else:
            is_worse = unserved_val > worst_unserved_kwh
        if is_worse:
            worst_start_step = start_step
            worst_unserved_kwh = unserved_val
            worst_hours_survived = hours_val

    windows_evaluated = len(start_indices)
    sorted_hours = sorted(hours_list)
    survival_probability_pct = 100.0 * survived_count / windows_evaluated

    return {
        "windows_evaluated": windows_evaluated,
        "outage_duration_hours": outage_steps * dt_hours,
        "outage_steps": outage_steps,
        "dt_hours": dt_hours,
        "stride": stride,
        "wrap_around": wrap_around,
        "survived_count": survived_count,
        "survival_probability_pct": survival_probability_pct,
        "mean_hours_survived": math.fsum(hours_list) / windows_evaluated,
        "p10_hours_survived": _percentile(sorted_hours, 10.0),
        "p50_hours_survived": _percentile(sorted_hours, 50.0),
        "p90_hours_survived": _percentile(sorted_hours, 90.0),
        "min_hours_survived": sorted_hours[0],
        "max_hours_survived": sorted_hours[-1],
        "worst_start_step": worst_start_step,
        "worst_unserved_kwh": worst_unserved_kwh,
        "worst_hours_survived": worst_hours_survived,
        "expected_unserved_kwh": math.fsum(unserved_list) / windows_evaluated,
        "expected_voll_avoided_eur": math.fsum(voll_avoided_list) / windows_evaluated,
        "expected_voll_cost_eur": math.fsum(voll_cost_list) / windows_evaluated,
        "all_energy_balances_closed": all_balances_closed,
    }


def evaluate_reserve_and_n_minus_1(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate instantaneous N-0 and N-1 spinning and grid-forming reserve adequacy.

    Checks IEEE 1547 / EN 50549 islanded reserve adequacy under intact (N-0)
    operation and under every single-asset outage (N-1):
    - Dispatchable capacity (``bess``, ``chp``, ``generator``) must cover
      ``critical_load_kw * (1 + min_spinning_reserve_pct / 100) + pv_cloud_ramp_drop_kw``.
    - Available ramp headroom across dispatchable assets must cover
      ``pv_cloud_ramp_drop_kw``.
    - At least ``min_grid_forming_units`` (default 1) grid-forming asset with
      positive available power (``available_kw > 0``) must remain online to hold
      island voltage and frequency.

    Args:
        payload: Dict with ``assets`` (sequence of asset dicts),
            ``critical_load_kw`` (kW >= 0), optional ``pv_cloud_ramp_drop_kw``
            (kW >= 0, default 0.0), optional ``min_spinning_reserve_pct``
            (% >= 0, default 10.0), and optional ``min_grid_forming_units``
            (int >= 1, default 1).

    Returns:
        Dict with N-0 and N-1 adequacy verdicts, reserve margins (kW),
        grid-forming adequacy, binding contingency asset ID, and per-asset
        contingency details.
    """
    data = _require_mapping(payload, "payload")
    if "assets" not in data:
        raise ValueError("assets is required")
    raw_assets = data["assets"]
    if isinstance(raw_assets, (str, bytes, bytearray, Mapping)) or not isinstance(
        raw_assets, Sequence
    ):
        raise ValueError("assets must be a sequence of asset mappings")

    if "critical_load_kw" not in data:
        raise ValueError("critical_load_kw is required")
    critical_load_kw = _require_finite_float(
        data["critical_load_kw"], "critical_load_kw", min_value=0.0
    )
    pv_cloud_ramp_drop_kw = _require_finite_float(
        data.get("pv_cloud_ramp_drop_kw", 0.0),
        "pv_cloud_ramp_drop_kw",
        min_value=0.0,
    )
    min_spinning_reserve_pct = _require_finite_float(
        data.get("min_spinning_reserve_pct", _DEFAULT_MIN_SPINNING_RESERVE_PCT),
        "min_spinning_reserve_pct",
        min_value=0.0,
    )
    min_grid_forming_units = _require_int(
        data.get("min_grid_forming_units", _DEFAULT_MIN_GRID_FORMING_UNITS),
        "min_grid_forming_units",
        min_value=1,
    )

    parsed_assets: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, raw_asset in enumerate(raw_assets):
        asset_map = _require_mapping(raw_asset, f"assets[{idx}]")
        asset_id = _require_non_empty_str(
            asset_map.get("asset_id"), f"assets[{idx}].asset_id"
        )
        if asset_id in seen_ids:
            raise ValueError(f"Duplicate asset_id: {asset_id!r}")
        seen_ids.add(asset_id)

        kind = _require_non_empty_str(
            asset_map.get("kind"), f"assets[{idx}].kind"
        ).lower()
        if kind not in _ALLOWED_ASSET_KINDS:
            raise ValueError(
                f"assets[{idx}].kind must be one of "
                f"{sorted(_ALLOWED_ASSET_KINDS)} (got {kind!r})"
            )

        if "available_kw" not in asset_map:
            raise ValueError(f"assets[{idx}].available_kw is required")
        available_kw = _require_finite_float(
            asset_map["available_kw"], f"assets[{idx}].available_kw", min_value=0.0
        )

        is_dispatchable = kind in _DISPATCHABLE_ASSET_KINDS
        default_grid_forming = is_dispatchable
        if "grid_forming" in asset_map and asset_map["grid_forming"] is not None:
            grid_forming = _require_bool(
                asset_map["grid_forming"], f"assets[{idx}].grid_forming"
            )
        else:
            grid_forming = default_grid_forming

        default_ramp_kw = available_kw if is_dispatchable else 0.0
        if (
            "ramp_headroom_kw" in asset_map
            and asset_map["ramp_headroom_kw"] is not None
        ):
            ramp_headroom_kw = _require_finite_float(
                asset_map["ramp_headroom_kw"],
                f"assets[{idx}].ramp_headroom_kw",
                min_value=0.0,
            )
        else:
            ramp_headroom_kw = default_ramp_kw

        parsed_assets.append(
            {
                "asset_id": asset_id,
                "kind": kind,
                "available_kw": available_kw,
                "is_dispatchable": is_dispatchable,
                "grid_forming": grid_forming,
                "ramp_headroom_kw": ramp_headroom_kw,
            }
        )

    spinning_reserve_kw = critical_load_kw * (min_spinning_reserve_pct / 100.0)
    required_capacity_kw = math.fsum(
        [critical_load_kw, spinning_reserve_kw, pv_cloud_ramp_drop_kw]
    )

    def _assess_subset(subset: list[dict[str, Any]]) -> dict[str, Any]:
        dispatchable_kw = math.fsum(
            [float(a["available_kw"]) for a in subset if bool(a["is_dispatchable"])]
        )
        pv_kw = math.fsum(
            [float(a["available_kw"]) for a in subset if a["kind"] == "pv"]
        )
        ramp_headroom_kw = math.fsum(
            [float(a["ramp_headroom_kw"]) for a in subset if bool(a["is_dispatchable"])]
        )
        gf_count = len(
            [
                a
                for a in subset
                if bool(a["grid_forming"]) and float(a["available_kw"]) > 0.0
            ]
        )

        reserve_margin_kw = math.fsum([dispatchable_kw, -required_capacity_kw])
        ramp_margin_kw = math.fsum([ramp_headroom_kw, -pv_cloud_ramp_drop_kw])
        cap_tol = _ABS_TOL * max(1.0, required_capacity_kw, dispatchable_kw)
        ramp_tol = _ABS_TOL * max(1.0, pv_cloud_ramp_drop_kw, ramp_headroom_kw)

        capacity_adequate = reserve_margin_kw >= -cap_tol
        ramp_adequate = ramp_margin_kw >= -ramp_tol
        grid_forming_adequate = gf_count >= min_grid_forming_units
        adequate = capacity_adequate and ramp_adequate and grid_forming_adequate

        return {
            "available_dispatchable_kw": dispatchable_kw,
            "available_pv_kw": pv_kw,
            "available_ramp_headroom_kw": ramp_headroom_kw,
            "grid_forming_units": gf_count,
            "reserve_margin_kw": reserve_margin_kw,
            "reserve_shortfall_kw": max(0.0, -reserve_margin_kw),
            "ramp_margin_kw": ramp_margin_kw,
            "capacity_adequate": capacity_adequate,
            "ramp_adequate": ramp_adequate,
            "grid_forming_adequate": grid_forming_adequate,
            "adequate": adequate,
        }

    n0 = _assess_subset(parsed_assets)

    contingencies: list[dict[str, Any]] = []
    binding_sort_key: tuple[int, float, float, int, float, str] | None = None
    binding_contingency_asset_id: str | None = None

    for out_idx, lost_asset in enumerate(parsed_assets):
        remaining = [a for idx, a in enumerate(parsed_assets) if idx != out_idx]
        state = _assess_subset(remaining)
        entry: dict[str, Any] = {
            "outaged_asset_id": lost_asset["asset_id"],
            "outaged_kind": lost_asset["kind"],
            "outaged_available_kw": lost_asset["available_kw"],
            "outaged_grid_forming": lost_asset["grid_forming"],
            **state,
        }
        contingencies.append(entry)

        sort_key = (
            0 if not bool(state["adequate"]) else 1,
            float(state["reserve_margin_kw"]),
            float(state["ramp_margin_kw"]),
            0 if not bool(state["grid_forming_adequate"]) else 1,
            -float(lost_asset["available_kw"]),
            str(lost_asset["asset_id"]),
        )
        if binding_sort_key is None or sort_key < binding_sort_key:
            binding_sort_key = sort_key
            binding_contingency_asset_id = str(lost_asset["asset_id"])

    if contingencies:
        n1_adequate = all(bool(c["adequate"]) for c in contingencies)
        n1_grid_forming_adequate = all(
            bool(c["grid_forming_adequate"]) for c in contingencies
        )
        n1_worst_reserve_margin_kw = min(
            float(c["reserve_margin_kw"]) for c in contingencies
        )
        n1_max_reserve_shortfall_kw = max(0.0, -n1_worst_reserve_margin_kw)
    else:
        n1_adequate = False
        n1_grid_forming_adequate = False
        n1_worst_reserve_margin_kw = float(n0["reserve_margin_kw"])
        n1_max_reserve_shortfall_kw = float(n0["reserve_shortfall_kw"])

    return {
        "critical_load_kw": critical_load_kw,
        "pv_cloud_ramp_drop_kw": pv_cloud_ramp_drop_kw,
        "min_spinning_reserve_pct": min_spinning_reserve_pct,
        "spinning_reserve_kw": spinning_reserve_kw,
        "required_capacity_kw": required_capacity_kw,
        "min_grid_forming_units": min_grid_forming_units,
        "n0_available_dispatchable_kw": n0["available_dispatchable_kw"],
        "n0_grid_forming_units": n0["grid_forming_units"],
        "n0_grid_forming_adequate": n0["grid_forming_adequate"],
        "n0_reserve_margin_kw": n0["reserve_margin_kw"],
        "n0_reserve_shortfall_kw": n0["reserve_shortfall_kw"],
        "n0_adequate": n0["adequate"],
        "n1_adequate": n1_adequate,
        "n1_grid_forming_adequate": n1_grid_forming_adequate,
        "n1_worst_reserve_margin_kw": n1_worst_reserve_margin_kw,
        "n1_max_reserve_shortfall_kw": n1_max_reserve_shortfall_kw,
        "binding_contingency_asset_id": binding_contingency_asset_id,
        "contingencies": contingencies,
    }


def evaluate_microgrid_resilience(payload: dict[str, Any]) -> dict[str, Any]:
    """Run unified outage survivability, optional annual sweep, and N-0/N-1 audit.

    Top-level shared parameters (``bess``, ``generator``, ``voll_eur_per_kwh``,
    ``dt_hours``) are inherited by ``outage`` and ``sweep`` only when omitted
    from the respective sub-payload (explicit sub-payload values, including
    ``None`` or ``0.0``, are never overridden).

    Args:
        payload: Dict with required ``outage`` (dict for
            ``simulate_islanding_outage``), required ``reserve`` (dict for
            ``evaluate_reserve_and_n_minus_1``), optional ``sweep`` (dict for
            ``evaluate_outage_survivability_sweep``), optional shared keys
            (``bess``, ``generator``, ``voll_eur_per_kwh``, ``dt_hours``), and
            optional verdict thresholds ``min_sweep_survival_pct`` (default 95.0)
            and ``min_partial_served_pct`` (default 80.0).

    Returns:
        Dict with ``verdict`` (``"RESILIENT" | "PARTIAL" | "AT_RISK"``),
        ``outage``, ``sweep``, ``reserve``, and ``audit`` receipt.
    """
    data = _require_mapping(payload, "payload")
    if "outage" not in data:
        raise ValueError("outage payload is required")
    if "reserve" not in data:
        raise ValueError("reserve payload is required")

    raw_outage = _require_mapping(data["outage"], "outage")
    raw_reserve = _require_mapping(data["reserve"], "reserve")
    raw_sweep = data.get("sweep")
    if raw_sweep is not None:
        raw_sweep = _require_mapping(raw_sweep, "sweep")

    min_sweep_survival_pct = _require_finite_float(
        data.get("min_sweep_survival_pct", _DEFAULT_MIN_SWEEP_SURVIVAL_PCT),
        "min_sweep_survival_pct",
        min_value=0.0,
        max_value=100.0,
    )
    min_partial_served_pct = _require_finite_float(
        data.get("min_partial_served_pct", _DEFAULT_MIN_PARTIAL_SERVED_PCT),
        "min_partial_served_pct",
        min_value=0.0,
        max_value=100.0,
    )

    outage_payload: dict[str, Any] = dict(raw_outage)
    for key in _SHARED_ORCHESTRATOR_KEYS:
        if key not in outage_payload and key in data:
            outage_payload[key] = data[key]

    outage_result = simulate_islanding_outage(outage_payload)

    sweep_result: dict[str, Any] | None = None
    if raw_sweep is not None:
        sweep_payload: dict[str, Any] = dict(raw_sweep)
        for key in _SHARED_ORCHESTRATOR_KEYS:
            if key not in sweep_payload and key in data:
                sweep_payload[key] = data[key]
        sweep_result = evaluate_outage_survivability_sweep(sweep_payload)

    reserve_result = evaluate_reserve_and_n_minus_1(dict(raw_reserve))

    outage_survived = bool(outage_result["survived_full_outage"])
    served_pct = float(outage_result["critical_load_served_pct"])
    n0_ok = bool(reserve_result["n0_adequate"])
    n1_ok = bool(reserve_result["n1_adequate"])
    n1_gf_ok = bool(reserve_result["n1_grid_forming_adequate"])
    sweep_ok: bool | None = (
        None
        if sweep_result is None
        else float(sweep_result["survival_probability_pct"])
        >= min_sweep_survival_pct - _ABS_TOL
    )

    reasons: list[str] = []
    if not outage_survived:
        reasons.append(
            f"Outage window not fully survived "
            f"({outage_result['hours_survived']:.2f}h / "
            f"{outage_result['outage_duration_hours']:.2f}h)"
        )
    if sweep_ok is False and sweep_result is not None:
        reasons.append(
            f"Annual sweep survival probability "
            f"{sweep_result['survival_probability_pct']:.2f}% < "
            f"{min_sweep_survival_pct:.2f}% target"
        )
    if not n0_ok:
        reasons.append("N-0 spinning or grid-forming reserve inadequate")
    if not n1_ok:
        reasons.append(
            f"N-1 contingency inadequate "
            f"(binding asset: {reserve_result['binding_contingency_asset_id']})"
        )

    if outage_survived and n0_ok and n1_ok and (sweep_ok is not False):
        verdict = "RESILIENT"
    elif n0_ok and (outage_survived or served_pct >= min_partial_served_pct - _ABS_TOL):
        verdict = "PARTIAL"
    else:
        verdict = "AT_RISK"

    audit: dict[str, Any] = {
        "standard_references": ["IEEE 1547-2018", "EN 50549-1/-2"],
        "energy_balance_closed": bool(outage_result["energy_balance_closed"]),
        "bess_balance_closed": bool(outage_result["bess_balance_closed"]),
        "fuel_balance_closed": bool(outage_result["fuel_balance_closed"]),
        "sweep_evaluated": sweep_result is not None,
        "sweep_energy_balances_closed": (
            None
            if sweep_result is None
            else bool(sweep_result["all_energy_balances_closed"])
        ),
        "min_sweep_survival_pct": min_sweep_survival_pct,
        "min_partial_served_pct": min_partial_served_pct,
        "checks": {
            "outage_survived_full": outage_survived,
            "sweep_meets_target": sweep_ok,
            "n0_adequate": n0_ok,
            "n1_adequate": n1_ok,
            "n1_grid_forming_adequate": n1_gf_ok,
        },
        "reasons": reasons,
    }

    return {
        "verdict": verdict,
        "outage": outage_result,
        "sweep": sweep_result,
        "reserve": reserve_result,
        "audit": audit,
    }
