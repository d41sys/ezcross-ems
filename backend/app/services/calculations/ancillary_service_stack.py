"""ENTSO-E EBGL multi-market ancillary service stacking engine.

Provides pure, deterministic calculation functions for European BESS and flexible
asset revenue stacking across:
- Symmetric FCR (4h blocks, FCR Cooperation Limited Energy Reservoir 15m/30m SoC
  headroom and automatic LER SoC-recovery rules)
- Asymmetric aFRR capacity + activation energy (PICASSO)
- Asymmetric mFRR capacity + activation energy (MARI)
- Day-Ahead (DA) spot arbitrage
- Behind-the-meter peak shaving (capacity tariff demand management)

Pure stdlib-only module: no DB, ORM, FastAPI, numpy, or third-party imports.
All public functions take ``dict[str, Any]`` and return ``dict[str, Any]``.
"""

from __future__ import annotations

import math
from typing import Any

# ---------------------------------------------------------------------------
# Module-level defaults (ENTSO-E EBGL / FCR Cooperation / PICASSO / MARI)
# ---------------------------------------------------------------------------
_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_ETA_CHARGE: float = 0.95
_DEFAULT_ETA_DISCHARGE: float = 0.95
_DEFAULT_FCR_LER_DURATION_H: float = 0.5  # 30-min FCR Cooperation LER headroom
_DEFAULT_AFRR_RESERVE_H: float = 0.25  # 15-min PICASSO MTU activation reserve
_DEFAULT_MFRR_RESERVE_H: float = 0.25  # 15-min MARI MTU activation reserve
_DEFAULT_FCR_BLOCK_HOURS: float = 4.0  # 4-hour symmetric FCR product blocks
_DEFAULT_MIN_BID_KW: float = 0.0
_DEFAULT_DEGRADATION_EUR_PER_KWH: float = 0.0
_DEFAULT_NON_DELIVERY_PENALTY_EUR_PER_KWH: float = 0.50  # 500 EUR/MWh
_DEFAULT_CAPACITY_TARIFF_EUR_PER_KW: float = 0.0

_BID_KEYS: tuple[str, ...] = (
    "p_fcr_kw",
    "p_afrr_up_kw",
    "p_afrr_down_kw",
    "p_mfrr_up_kw",
    "p_mfrr_down_kw",
    "p_da_kw",
    "p_da_export_kw",
    "p_da_import_kw",
    "p_peak_shave_kw",
)

_PRICE_AND_LOAD_KEYS: tuple[str, ...] = (
    "fcr_capacity_eur_per_mw_h",
    "afrr_up_capacity_eur_per_mw_h",
    "afrr_down_capacity_eur_per_mw_h",
    "mfrr_up_capacity_eur_per_mw_h",
    "mfrr_down_capacity_eur_per_mw_h",
    "afrr_up_energy_eur_per_mwh",
    "afrr_down_energy_eur_per_mwh",
    "mfrr_up_energy_eur_per_mwh",
    "mfrr_down_energy_eur_per_mwh",
    "da_price_eur_per_mwh",
    "site_load_kw",
)

_ACTIVATION_KEYS: tuple[str, ...] = (
    "fcr_activation_frac",
    "afrr_up_activation_frac",
    "afrr_down_activation_frac",
    "mfrr_up_activation_frac",
    "mfrr_down_activation_frac",
)


# ---------------------------------------------------------------------------
# Numerical tolerance & strict boundary validation helpers
# ---------------------------------------------------------------------------


def _tol(scale: float) -> float:
    """Return magnitude-scaled absolute tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


def _is_close(a: float, b: float, scale: float | None = None) -> bool:
    """Magnitude-scaled floating-point equality check."""
    ref_scale = max(abs(a), abs(b)) if scale is None else scale
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=_tol(ref_scale))


def _require_dict(params: Any) -> dict[str, Any]:
    if not isinstance(params, dict):
        raise ValueError("params must be a dictionary")
    return params


def _validate_bool(params: dict[str, Any], key: str, default: bool) -> bool:
    raw = params.get(key, default)
    if not isinstance(raw, bool):
        raise ValueError(f"{key} must be a bool")
    return raw


def _validate_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number (got {type(value).__name__})"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value})")
    if min_value is not None:
        if strict_min and result <= min_value:
            raise ValueError(f"{name} must be > {min_value} (got {result})")
        if not strict_min and result < min_value:
            raise ValueError(f"{name} must be >= {min_value} (got {result})")
    if max_value is not None and result > max_value:
        raise ValueError(f"{name} must be <= {max_value} (got {result})")
    return result


def _get_required_float(
    params: dict[str, Any],
    key: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> float:
    if key not in params or params[key] is None:
        raise ValueError(f"Missing required parameter: {key}")
    return _validate_float(
        params[key],
        key,
        min_value=min_value,
        max_value=max_value,
        strict_min=strict_min,
    )


def _get_optional_float(
    params: dict[str, Any],
    key: str,
    default: float | None,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> float | None:
    raw = params.get(key)
    if raw is None:
        return default
    return _validate_float(
        raw,
        key,
        min_value=min_value,
        max_value=max_value,
        strict_min=strict_min,
    )


def _validate_series(
    raw: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{name} must be a list or tuple of numbers")
    if len(raw) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(raw) != expected_len:
        raise ValueError(
            f"{name} length ({len(raw)}) does not match expected horizon length ({expected_len})"
        )
    out: list[float] = []
    for idx, item in enumerate(raw):
        out.append(
            _validate_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
            )
        )
    return out


def _infer_horizon_length(
    params: dict[str, Any], candidate_keys: tuple[str, ...]
) -> int:
    inferred: int | None = None
    inferred_key: str = ""
    for key in candidate_keys:
        raw = params.get(key)
        if raw is None:
            continue
        if not isinstance(raw, (list, tuple)):
            raise ValueError(f"{key} must be a list or tuple of numbers")
        if len(raw) == 0:
            raise ValueError(f"{key} must not be empty")
        if inferred is None:
            inferred = len(raw)
            inferred_key = key
        elif len(raw) != inferred:
            raise ValueError(
                f"Mismatched series length: {key} has {len(raw)} steps, "
                f"expected {inferred} from {inferred_key}"
            )
    if inferred is None:
        raise ValueError("At least one non-empty time-series input is required")
    return inferred


def _get_series_or_zeros(
    params: dict[str, Any],
    key: str,
    n_steps: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    raw = params.get(key)
    if raw is None:
        return [0.0] * n_steps
    return _validate_series(
        raw,
        key,
        expected_len=n_steps,
        min_value=min_value,
        max_value=max_value,
    )


def _extract_da_export_import(
    params: dict[str, Any],
    n_steps: int,
) -> tuple[list[float], list[float], list[float]]:
    """Extract (p_da_kw, p_da_export_kw, p_da_import_kw) from signed or split DA inputs."""
    has_signed = params.get("p_da_kw") is not None
    has_split = (
        params.get("p_da_export_kw") is not None
        or params.get("p_da_import_kw") is not None
    )
    if has_signed and has_split:
        raise ValueError(
            "Provide either signed p_da_kw or split p_da_export_kw/p_da_import_kw, not both"
        )
    if has_signed:
        p_da = _validate_series(params["p_da_kw"], "p_da_kw", expected_len=n_steps)
        p_exp = [val if val > 0.0 else 0.0 for val in p_da]
        p_imp = [-val if val < 0.0 else 0.0 for val in p_da]
        return p_da, p_exp, p_imp

    p_exp = _get_series_or_zeros(params, "p_da_export_kw", n_steps, min_value=0.0)
    p_imp = _get_series_or_zeros(params, "p_da_import_kw", n_steps, min_value=0.0)
    p_da = [p_exp[t] - p_imp[t] for t in range(n_steps)]
    return p_da, p_exp, p_imp


def _parse_battery_specs(params: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize BESS, grid, and market reserve timing specifications."""
    energy_capacity_kwh = _get_required_float(
        params, "energy_capacity_kwh", min_value=0.0, strict_min=True
    )
    p_charge_max_kw = _get_required_float(params, "p_charge_max_kw", min_value=0.0)
    p_discharge_max_kw = _get_required_float(
        params, "p_discharge_max_kw", min_value=0.0
    )

    soc_min_opt = _get_optional_float(
        params, "soc_min_kwh", 0.0, min_value=0.0, max_value=energy_capacity_kwh
    )
    soc_max_opt = _get_optional_float(
        params,
        "soc_max_kwh",
        energy_capacity_kwh,
        min_value=0.0,
        max_value=energy_capacity_kwh,
    )
    assert soc_min_opt is not None and soc_max_opt is not None
    if soc_min_opt > soc_max_opt:
        raise ValueError(
            f"soc_min_kwh ({soc_min_opt}) must be <= soc_max_kwh ({soc_max_opt})"
        )

    default_soc_init = 0.5 * (soc_min_opt + soc_max_opt)
    soc_initial_opt = _get_optional_float(
        params,
        "soc_initial_kwh",
        default_soc_init,
        min_value=soc_min_opt,
        max_value=soc_max_opt,
    )
    assert soc_initial_opt is not None

    eta_charge_opt = _get_optional_float(
        params,
        "eta_charge",
        _DEFAULT_ETA_CHARGE,
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_discharge_opt = _get_optional_float(
        params,
        "eta_discharge",
        _DEFAULT_ETA_DISCHARGE,
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    assert eta_charge_opt is not None and eta_discharge_opt is not None

    grid_import_limit_kw = _get_optional_float(
        params, "grid_import_limit_kw", None, min_value=0.0
    )
    grid_export_limit_kw = _get_optional_float(
        params, "grid_export_limit_kw", None, min_value=0.0
    )

    effective_p_charge_max_kw = (
        min(p_charge_max_kw, grid_import_limit_kw)
        if grid_import_limit_kw is not None
        else p_charge_max_kw
    )
    effective_p_discharge_max_kw = (
        min(p_discharge_max_kw, grid_export_limit_kw)
        if grid_export_limit_kw is not None
        else p_discharge_max_kw
    )

    dt_hours_opt = _get_optional_float(
        params, "dt_hours", _DEFAULT_DT_HOURS, min_value=0.0, strict_min=True
    )
    fcr_ler_duration_h_opt = _get_optional_float(
        params, "fcr_ler_duration_h", _DEFAULT_FCR_LER_DURATION_H, min_value=0.0
    )
    afrr_reserve_h_opt = _get_optional_float(
        params, "afrr_reserve_h", _DEFAULT_AFRR_RESERVE_H, min_value=0.0
    )
    mfrr_reserve_h_opt = _get_optional_float(
        params, "mfrr_reserve_h", _DEFAULT_MFRR_RESERVE_H, min_value=0.0
    )
    fcr_block_hours_opt = _get_optional_float(
        params,
        "fcr_block_hours",
        _DEFAULT_FCR_BLOCK_HOURS,
        min_value=0.0,
        strict_min=True,
    )
    min_bid_kw_opt = _get_optional_float(
        params, "min_bid_kw", _DEFAULT_MIN_BID_KW, min_value=0.0
    )
    assert (
        dt_hours_opt is not None
        and fcr_ler_duration_h_opt is not None
        and afrr_reserve_h_opt is not None
        and mfrr_reserve_h_opt is not None
        and fcr_block_hours_opt is not None
        and min_bid_kw_opt is not None
    )

    fcr_min_bid_kw = _get_optional_float(
        params, "fcr_min_bid_kw", min_bid_kw_opt, min_value=0.0
    )
    afrr_min_bid_kw = _get_optional_float(
        params, "afrr_min_bid_kw", min_bid_kw_opt, min_value=0.0
    )
    mfrr_min_bid_kw = _get_optional_float(
        params, "mfrr_min_bid_kw", min_bid_kw_opt, min_value=0.0
    )
    assert (
        fcr_min_bid_kw is not None
        and afrr_min_bid_kw is not None
        and mfrr_min_bid_kw is not None
    )

    enforce_fcr_blocks = _validate_bool(params, "enforce_fcr_blocks", True)
    steps_per_block = 1
    if enforce_fcr_blocks:
        raw_steps = fcr_block_hours_opt / dt_hours_opt
        rounded_steps = round(raw_steps)
        if rounded_steps < 1 or not _is_close(raw_steps, float(rounded_steps)):
            raise ValueError(
                f"fcr_block_hours ({fcr_block_hours_opt}) must be a positive integer "
                f"multiple of dt_hours ({dt_hours_opt})"
            )
        steps_per_block = rounded_steps

    return {
        "energy_capacity_kwh": energy_capacity_kwh,
        "p_charge_max_kw": p_charge_max_kw,
        "p_discharge_max_kw": p_discharge_max_kw,
        "effective_p_charge_max_kw": effective_p_charge_max_kw,
        "effective_p_discharge_max_kw": effective_p_discharge_max_kw,
        "soc_min_kwh": soc_min_opt,
        "soc_max_kwh": soc_max_opt,
        "soc_initial_kwh": soc_initial_opt,
        "eta_charge": eta_charge_opt,
        "eta_discharge": eta_discharge_opt,
        "dt_hours": dt_hours_opt,
        "fcr_ler_duration_h": fcr_ler_duration_h_opt,
        "afrr_reserve_h": afrr_reserve_h_opt,
        "mfrr_reserve_h": mfrr_reserve_h_opt,
        "fcr_block_hours": fcr_block_hours_opt,
        "enforce_fcr_blocks": enforce_fcr_blocks,
        "steps_per_block": steps_per_block,
        "min_bid_kw": min_bid_kw_opt,
        "fcr_min_bid_kw": fcr_min_bid_kw,
        "afrr_min_bid_kw": afrr_min_bid_kw,
        "mfrr_min_bid_kw": mfrr_min_bid_kw,
    }


# ---------------------------------------------------------------------------
# 1. Reserve Headroom & FCR Cooperation LER Feasibility Validator
# ---------------------------------------------------------------------------


def validate_ancillary_stack_feasibility(params: dict[str, Any]) -> dict[str, Any]:
    """Validate stacked power ceilings, FCR LER SoC headroom, blocks, and min bids.

    Args:
        params: Dictionary with BESS specs (``energy_capacity_kwh``, ``p_charge_max_kw``,
            ``p_discharge_max_kw``, optional ``soc_min_kwh``, ``soc_max_kwh``,
            ``eta_charge``, ``eta_discharge``, ``grid_import_limit_kw``,
            ``grid_export_limit_kw``, ``dt_hours``, ``fcr_ler_duration_h``,
            ``afrr_reserve_h``, ``mfrr_reserve_h``, ``fcr_block_hours``,
            ``enforce_fcr_blocks``, ``min_bid_kw``) and per-step bid/state series
            (``p_fcr_kw``, ``p_afrr_up_kw``, ``p_afrr_down_kw``, ``p_mfrr_up_kw``,
            ``p_mfrr_down_kw``, ``p_da_export_kw``/``p_da_import_kw`` or ``p_da_kw``,
            ``p_peak_shave_kw``, ``soc_kwh``).

    Returns:
        Dictionary containing ``feasible``, per-category violation counts and step
        indices, and per-step plus minimum headroom margins (kW and kWh).
    """
    p = _require_dict(params)
    specs = _parse_battery_specs(p)
    n_steps = _infer_horizon_length(p, (*_BID_KEYS, "soc_kwh"))

    p_fcr = _get_series_or_zeros(p, "p_fcr_kw", n_steps, min_value=0.0)
    p_afrr_up = _get_series_or_zeros(p, "p_afrr_up_kw", n_steps, min_value=0.0)
    p_afrr_down = _get_series_or_zeros(p, "p_afrr_down_kw", n_steps, min_value=0.0)
    p_mfrr_up = _get_series_or_zeros(p, "p_mfrr_up_kw", n_steps, min_value=0.0)
    p_mfrr_down = _get_series_or_zeros(p, "p_mfrr_down_kw", n_steps, min_value=0.0)
    _, p_da_export, p_da_import = _extract_da_export_import(p, n_steps)
    p_peak_shave = _get_series_or_zeros(p, "p_peak_shave_kw", n_steps, min_value=0.0)

    energy_cap: float = specs["energy_capacity_kwh"]
    if p.get("soc_kwh") is not None:
        soc = _validate_series(
            p["soc_kwh"],
            "soc_kwh",
            expected_len=n_steps,
            min_value=0.0,
            max_value=energy_cap,
        )
    else:
        soc_init: float = specs["soc_initial_kwh"]
        soc = [soc_init] * n_steps

    eff_dis_max: float = specs["effective_p_discharge_max_kw"]
    eff_chg_max: float = specs["effective_p_charge_max_kw"]
    soc_min: float = specs["soc_min_kwh"]
    soc_max: float = specs["soc_max_kwh"]
    eta_c: float = specs["eta_charge"]
    eta_d: float = specs["eta_discharge"]
    ler_h: float = specs["fcr_ler_duration_h"]
    afrr_h: float = specs["afrr_reserve_h"]
    mfrr_h: float = specs["mfrr_reserve_h"]
    enforce_blocks: bool = specs["enforce_fcr_blocks"]
    steps_per_block: int = specs["steps_per_block"]
    fcr_min_bid: float = specs["fcr_min_bid_kw"]
    afrr_min_bid: float = specs["afrr_min_bid_kw"]
    mfrr_min_bid: float = specs["mfrr_min_bid_kw"]

    power_up_margin: list[float] = []
    power_down_margin: list[float] = []
    soc_up_margin: list[float] = []
    soc_down_margin: list[float] = []

    power_up_idx: list[int] = []
    power_down_idx: list[int] = []
    soc_up_idx: list[int] = []
    soc_down_idx: list[int] = []
    min_bid_idx: list[int] = []
    min_bid_violations = 0

    for t in range(n_steps):
        stack_up = math.fsum(
            [
                p_fcr[t],
                p_afrr_up[t],
                p_mfrr_up[t],
                max(0.0, p_da_export[t]),
                p_peak_shave[t],
            ]
        )
        up_margin = eff_dis_max - stack_up
        power_up_margin.append(up_margin)
        if up_margin < -_tol(max(eff_dis_max, stack_up)):
            power_up_idx.append(t)

        stack_down = math.fsum(
            [
                p_fcr[t],
                p_afrr_down[t],
                p_mfrr_down[t],
                max(0.0, p_da_import[t]),
            ]
        )
        down_margin = eff_chg_max - stack_down
        power_down_margin.append(down_margin)
        if down_margin < -_tol(max(eff_chg_max, stack_down)):
            power_down_idx.append(t)

        req_soc_up = math.fsum(
            [
                ler_h * p_fcr[t] / eta_d,
                afrr_h * p_afrr_up[t] / eta_d,
                mfrr_h * p_mfrr_up[t] / eta_d,
            ]
        )
        avail_soc_up = soc[t] - soc_min
        s_up_margin = avail_soc_up - req_soc_up
        soc_up_margin.append(s_up_margin)
        if s_up_margin < -_tol(max(energy_cap, abs(avail_soc_up), req_soc_up)):
            soc_up_idx.append(t)

        req_soc_down = math.fsum(
            [
                ler_h * p_fcr[t] * eta_c,
                afrr_h * p_afrr_down[t] * eta_c,
                mfrr_h * p_mfrr_down[t] * eta_c,
            ]
        )
        avail_soc_down = soc_max - soc[t]
        s_down_margin = avail_soc_down - req_soc_down
        soc_down_margin.append(s_down_margin)
        if s_down_margin < -_tol(max(energy_cap, abs(avail_soc_down), req_soc_down)):
            soc_down_idx.append(t)

        step_bid_checks = (
            (p_fcr[t], fcr_min_bid),
            (p_afrr_up[t], afrr_min_bid),
            (p_afrr_down[t], afrr_min_bid),
            (p_mfrr_up[t], mfrr_min_bid),
            (p_mfrr_down[t], mfrr_min_bid),
        )
        step_had_min_bid_violation = False
        for bid_val, min_thresh in step_bid_checks:
            if min_thresh > 0.0:
                bid_tol = _tol(min_thresh)
                if bid_val > bid_tol and bid_val + bid_tol < min_thresh:
                    min_bid_violations += 1
                    step_had_min_bid_violation = True
        if step_had_min_bid_violation:
            min_bid_idx.append(t)

    block_idx: list[int] = []
    if enforce_blocks and steps_per_block > 1:
        for b_start in range(0, n_steps, steps_per_block):
            b_end = min(b_start + steps_per_block, n_steps)
            ref_val = p_fcr[b_start]
            for t in range(b_start + 1, b_end):
                scale = max(abs(ref_val), abs(p_fcr[t]), eff_dis_max)
                if not _is_close(p_fcr[t], ref_val, scale=scale):
                    block_idx.append(t)

    total_violations = (
        len(power_up_idx)
        + len(power_down_idx)
        + len(soc_up_idx)
        + len(soc_down_idx)
        + len(block_idx)
        + min_bid_violations
    )

    return {
        "feasible": total_violations == 0,
        "n_steps": n_steps,
        "effective_p_discharge_max_kw": eff_dis_max,
        "effective_p_charge_max_kw": eff_chg_max,
        "power_up_violations": len(power_up_idx),
        "power_up_violation_indices": power_up_idx,
        "power_down_violations": len(power_down_idx),
        "power_down_violation_indices": power_down_idx,
        "soc_up_violations": len(soc_up_idx),
        "soc_up_violation_indices": soc_up_idx,
        "soc_down_violations": len(soc_down_idx),
        "soc_down_violation_indices": soc_down_idx,
        "block_constancy_violations": len(block_idx),
        "block_constancy_violation_indices": block_idx,
        "min_bid_violations": min_bid_violations,
        "min_bid_violation_indices": min_bid_idx,
        "total_violations": total_violations,
        "power_up_margin_kw": power_up_margin,
        "power_down_margin_kw": power_down_margin,
        "soc_up_margin_kwh": soc_up_margin,
        "soc_down_margin_kwh": soc_down_margin,
        "min_power_up_margin_kw": min(power_up_margin),
        "min_power_down_margin_kw": min(power_down_margin),
        "min_soc_up_margin_kwh": min(soc_up_margin),
        "min_soc_down_margin_kwh": min(soc_down_margin),
    }


# ---------------------------------------------------------------------------
# 2. Co-Stacked Reserve Allocation & Dispatch
# ---------------------------------------------------------------------------


def _compute_da_marginal_signals(
    da_price: list[float],
    dt_hours: float,
    eta_c: float,
    eta_d: float,
    degradation_eur_per_kwh: float,
    enable_da: bool,
) -> tuple[list[float], list[float]]:
    """Compute per-step DA discharge/charge marginal values (EUR/MW/h)."""
    n_steps = len(da_price)
    if not enable_da:
        return [0.0] * n_steps, [0.0] * n_steps

    steps_per_day = max(1, round(24.0 / dt_hours))
    rt_eff = eta_c * eta_d
    deg_dis_mwh = 1000.0 * degradation_eur_per_kwh * (1.0 + 1.0 / rt_eff)
    deg_chg_mwh = 1000.0 * degradation_eur_per_kwh * (1.0 + rt_eff)
    deg_neg_mwh = 1000.0 * degradation_eur_per_kwh

    da_dis_val = [0.0] * n_steps
    da_chg_val = [0.0] * n_steps

    for d_start in range(0, n_steps, steps_per_day):
        d_end = min(d_start + steps_per_day, n_steps)
        window = sorted(da_price[d_start:d_end])
        w_len = len(window)
        if w_len == 1:
            if da_price[d_start] < 0.0:
                neg_margin = -da_price[d_start] - deg_neg_mwh
                if neg_margin > 0.0:
                    da_chg_val[d_start] = neg_margin
            continue

        low_idx = (w_len - 1) // 4
        high_idx = w_len - 1 - low_idx
        p_low = window[low_idx]
        p_high = window[high_idx]

        for t in range(d_start, d_end):
            price_t = da_price[t]
            if price_t >= p_high:
                margin_dis = (price_t - p_low / rt_eff) - deg_dis_mwh
                if margin_dis > 0.0:
                    da_dis_val[t] = margin_dis
            if price_t <= p_low or price_t < 0.0:
                margin_chg = (p_high * rt_eff - price_t) - deg_chg_mwh
                if price_t < 0.0:
                    margin_chg = max(margin_chg, -price_t - deg_neg_mwh)
                if margin_chg > 0.0:
                    da_chg_val[t] = margin_chg

    # Prevent positive-price charging at the tail when no discharge step remains.
    seen_future_dis = False
    for t in range(n_steps - 1, -1, -1):
        if da_dis_val[t] > 0.0:
            seen_future_dis = True
        elif not seen_future_dis and da_price[t] >= 0.0:
            da_chg_val[t] = 0.0

    return da_dis_val, da_chg_val


def _allocate_asymmetric_pair(
    rem_power_kw: float,
    rem_soc_kwh: float,
    *,
    is_upward: bool,
    eta: float,
    afrr_enabled: bool,
    afrr_price: float,
    afrr_reserve_h: float,
    afrr_min_bid: float,
    mfrr_enabled: bool,
    mfrr_price: float,
    mfrr_reserve_h: float,
    mfrr_min_bid: float,
) -> tuple[float, float, float, float]:
    """Allocate remaining headroom between aFRR and mFRR by descending price.

    Returns ``(p_afrr_kw, p_mfrr_kw, remaining_power_kw, remaining_soc_kwh)``.
    """
    candidates: list[tuple[float, str, float, float]] = []
    if afrr_enabled and afrr_price > 0.0:
        candidates.append((afrr_price, "afrr", afrr_reserve_h, afrr_min_bid))
    if mfrr_enabled and mfrr_price > 0.0:
        candidates.append((mfrr_price, "mfrr", mfrr_reserve_h, mfrr_min_bid))
    candidates.sort(key=lambda item: item[0], reverse=True)

    p_afrr = 0.0
    p_mfrr = 0.0
    rem_pw = max(0.0, rem_power_kw)
    rem_soc = max(0.0, rem_soc_kwh)

    for _, svc, res_h, min_bid in candidates:
        if rem_pw <= 0.0:
            break
        if res_h > 0.0:
            soc_pw_cap = (
                (rem_soc * eta / res_h) if is_upward else (rem_soc / (res_h * eta))
            )
            alloc = min(rem_pw, max(0.0, soc_pw_cap))
        else:
            alloc = rem_pw
        if alloc <= 0.0 or (min_bid > 0.0 and alloc + _tol(min_bid) < min_bid):
            continue
        if svc == "afrr":
            p_afrr = alloc
        else:
            p_mfrr = alloc
        rem_pw = max(0.0, rem_pw - alloc)
        used_soc = (res_h * alloc / eta) if is_upward else (res_h * alloc * eta)
        rem_soc = max(0.0, rem_soc - used_soc)

    return p_afrr, p_mfrr, rem_pw, rem_soc


def _score_candidate_schedule(
    schedule: dict[str, Any],
    *,
    dt_hours: float,
    fcr_price: list[float],
    afrr_up_price: list[float],
    afrr_down_price: list[float],
    mfrr_up_price: list[float],
    mfrr_down_price: list[float],
    da_price: list[float],
    site_load: list[float] | None,
    capacity_tariff_eur_per_kw: float,
    degradation_eur_per_kwh: float,
) -> dict[str, float]:
    """Compute expected revenue and net value (EUR) for a candidate schedule."""
    n_steps = len(da_price)
    p_fcr: list[float] = schedule["p_fcr_kw"]
    p_afrr_up: list[float] = schedule["p_afrr_up_kw"]
    p_afrr_down: list[float] = schedule["p_afrr_down_kw"]
    p_mfrr_up: list[float] = schedule["p_mfrr_up_kw"]
    p_mfrr_down: list[float] = schedule["p_mfrr_down_kw"]
    p_da: list[float] = schedule["p_da_kw"]
    p_ps: list[float] = schedule["p_peak_shave_kw"]

    cap_rev = math.fsum(
        [
            math.fsum(p_fcr[t] * fcr_price[t] for t in range(n_steps)),
            math.fsum(p_afrr_up[t] * afrr_up_price[t] for t in range(n_steps)),
            math.fsum(p_afrr_down[t] * afrr_down_price[t] for t in range(n_steps)),
            math.fsum(p_mfrr_up[t] * mfrr_up_price[t] for t in range(n_steps)),
            math.fsum(p_mfrr_down[t] * mfrr_down_price[t] for t in range(n_steps)),
        ]
    ) * (dt_hours / 1000.0)

    da_rev = math.fsum(p_da[t] * da_price[t] for t in range(n_steps)) * (
        dt_hours / 1000.0
    )

    ps_savings = 0.0
    if site_load is not None and capacity_tariff_eur_per_kw > 0.0:
        base_peak = max(site_load)
        shaved_peak = max(max(0.0, site_load[t] - p_ps[t]) for t in range(n_steps))
        ps_savings = max(0.0, base_peak - shaved_peak) * capacity_tariff_eur_per_kw

    throughput_kwh = (
        math.fsum(abs(p_da[t]) + p_ps[t] for t in range(n_steps)) * dt_hours
    )
    deg_cost = throughput_kwh * degradation_eur_per_kwh
    net_val = math.fsum([cap_rev, da_rev, ps_savings, -deg_cost])

    return {
        "expected_capacity_revenue_eur": cap_rev,
        "expected_da_arbitrage_eur": da_rev,
        "expected_peak_shaving_savings_eur": ps_savings,
        "expected_degradation_cost_eur": deg_cost,
        "expected_net_value_eur": net_val,
    }


def _run_allocation_pass(
    *,
    mode: str,
    specs: dict[str, Any],
    n_steps: int,
    fcr_price: list[float],
    afrr_up_price: list[float],
    afrr_down_price: list[float],
    mfrr_up_price: list[float],
    mfrr_down_price: list[float],
    da_dis_val: list[float],
    da_chg_val: list[float],
    site_load: list[float] | None,
    peak_threshold_kw: float | None,
    enable_fcr: bool,
    enable_afrr: bool,
    enable_mfrr: bool,
    enable_da: bool,
    enable_peak_shaving: bool,
) -> dict[str, Any]:
    """Run one O(N) feasible block-and-step allocation pass.

    Modes:
        - ``reserve_priority``: FCR & reserves claim headroom first; DA operates inside
          the LER-safe SoC band.
        - ``marginal_value``: Marginal value comparison per block/step between FCR,
          asymmetric reserves, and DA arbitrage.
        - ``da_first``: Peak shaving and DA arbitrage schedule first across full SoC
          range, then asymmetric reserves and residual symmetric FCR stack on remaining
          power and SoC headroom.
    """
    eff_dis_max: float = specs["effective_p_discharge_max_kw"]
    eff_chg_max: float = specs["effective_p_charge_max_kw"]
    soc_min: float = specs["soc_min_kwh"]
    soc_max: float = specs["soc_max_kwh"]
    soc_init: float = specs["soc_initial_kwh"]
    eta_c: float = specs["eta_charge"]
    eta_d: float = specs["eta_discharge"]
    dt_hours: float = specs["dt_hours"]
    ler_h: float = specs["fcr_ler_duration_h"]
    afrr_h: float = specs["afrr_reserve_h"]
    mfrr_h: float = specs["mfrr_reserve_h"]
    steps_per_block: int = specs["steps_per_block"]
    fcr_min_bid: float = specs["fcr_min_bid_kw"]
    afrr_min_bid: float = specs["afrr_min_bid_kw"]
    mfrr_min_bid: float = specs["mfrr_min_bid_kw"]

    p_fcr = [0.0] * n_steps
    p_afrr_up = [0.0] * n_steps
    p_afrr_down = [0.0] * n_steps
    p_mfrr_up = [0.0] * n_steps
    p_mfrr_down = [0.0] * n_steps
    p_da = [0.0] * n_steps
    p_peak_shave = [0.0] * n_steps
    scheduled_soc = [0.0] * n_steps

    # LER-safe DA SoC bounds for reserve_priority mode
    da_soc_lo = soc_min
    da_soc_hi = soc_max
    if (
        mode == "reserve_priority"
        and enable_fcr
        and ler_h > 0.0
        and any(val > 0.0 for val in fcr_price)
    ):
        p_fcr_struct = min(
            eff_dis_max,
            eff_chg_max,
            (soc_max - soc_min) / (ler_h * (1.0 / eta_d + eta_c)),
        )
        da_soc_lo = soc_min + ler_h * p_fcr_struct / eta_d
        da_soc_hi = soc_max - ler_h * p_fcr_struct * eta_c
        if da_soc_lo > da_soc_hi:
            mid = 0.5 * (da_soc_lo + da_soc_hi)
            da_soc_lo = mid
            da_soc_hi = mid

    soc = soc_init

    for b_start in range(0, n_steps, steps_per_block):
        b_end = min(b_start + steps_per_block, n_steps)
        b_len = b_end - b_start

        ps_need = [0.0] * b_len
        if (
            enable_peak_shaving
            and site_load is not None
            and peak_threshold_kw is not None
        ):
            for offset in range(b_len):
                excess = site_load[b_start + offset] - peak_threshold_kw
                if excess > 0.0:
                    ps_need[offset] = excess

        avg_fcr = math.fsum(fcr_price[b_start:b_end]) / b_len if enable_fcr else 0.0

        if mode == "reserve_priority":
            fcr_first = enable_fcr and avg_fcr > 0.0
        elif mode == "marginal_value":
            non_fcr_terms: list[float] = []
            for t in range(b_start, b_end):
                best_up = max(
                    afrr_up_price[t] if enable_afrr else 0.0,
                    mfrr_up_price[t] if enable_mfrr else 0.0,
                    da_dis_val[t] if enable_da else 0.0,
                )
                best_dn = max(
                    afrr_down_price[t] if enable_afrr else 0.0,
                    mfrr_down_price[t] if enable_mfrr else 0.0,
                    da_chg_val[t] if enable_da else 0.0,
                )
                non_fcr_terms.append(best_up + best_dn)
            avg_non_fcr = math.fsum(non_fcr_terms) / b_len
            fcr_first = enable_fcr and avg_fcr > 0.0 and avg_fcr >= avg_non_fcr
        else:
            fcr_first = False

        if fcr_first:
            # Size maximum feasible constant FCR bid across block B after peak shaving
            s_tmp = soc
            fcr_cap = min(eff_dis_max, eff_chg_max)
            block_ps = [0.0] * b_len
            for offset in range(b_len):
                max_ps_soc = max(0.0, (s_tmp - soc_min) * eta_d / dt_hours)
                ps_kw = min(ps_need[offset], eff_dis_max, max_ps_soc)
                block_ps[offset] = ps_kw
                s_next_tmp = s_tmp - ps_kw * dt_hours / eta_d
                rem_up_pw = max(0.0, eff_dis_max - ps_kw)
                rem_dn_pw = eff_chg_max
                if ler_h > 0.0:
                    soc_up_cap = max(0.0, (s_next_tmp - soc_min) * eta_d / ler_h)
                    soc_dn_cap = max(0.0, (soc_max - s_tmp) / (ler_h * eta_c))
                else:
                    soc_up_cap = rem_up_pw
                    soc_dn_cap = rem_dn_pw
                fcr_cap = min(fcr_cap, rem_up_pw, rem_dn_pw, soc_up_cap, soc_dn_cap)
                s_tmp = max(soc_min, min(soc_max, s_next_tmp))

            fcr_block = (
                0.0
                if fcr_cap <= 0.0
                or (fcr_min_bid > 0.0 and fcr_cap + _tol(fcr_min_bid) < fcr_min_bid)
                else fcr_cap
            )
            fcr_up_kwh = ler_h * fcr_block / eta_d
            fcr_dn_kwh = ler_h * fcr_block * eta_c

            for offset in range(b_len):
                t = b_start + offset
                scheduled_soc[t] = soc
                p_fcr[t] = fcr_block
                p_peak_shave[t] = block_ps[offset]

                rem_up = max(0.0, eff_dis_max - fcr_block - block_ps[offset])
                rem_dn = max(0.0, eff_chg_max - fcr_block)
                soc_after_ps = soc - block_ps[offset] * dt_hours / eta_d
                future_ps_kwh = (
                    math.fsum(block_ps[offset + 1 :]) * dt_hours / eta_d
                    if offset + 1 < b_len
                    else 0.0
                )

                step_lo = max(soc_min + fcr_up_kwh + future_ps_kwh, da_soc_lo)
                step_hi = min(soc_max - fcr_dn_kwh, da_soc_hi)

                best_up_res = max(
                    afrr_up_price[t] if enable_afrr else 0.0,
                    mfrr_up_price[t] if enable_mfrr else 0.0,
                )
                best_dn_res = max(
                    afrr_down_price[t] if enable_afrr else 0.0,
                    mfrr_down_price[t] if enable_mfrr else 0.0,
                )

                da_kw = 0.0
                if (
                    enable_da
                    and da_dis_val[t] > best_up_res
                    and rem_up > 0.0
                    and soc_after_ps > step_lo
                ):
                    da_kw = min(rem_up, (soc_after_ps - step_lo) * eta_d / dt_hours)
                    rem_up = max(0.0, rem_up - da_kw)
                elif (
                    enable_da
                    and da_chg_val[t] > best_dn_res
                    and rem_dn > 0.0
                    and soc_after_ps < step_hi
                    and block_ps[offset] == 0.0
                ):
                    chg_kw = min(rem_dn, (step_hi - soc_after_ps) / (dt_hours * eta_c))
                    da_kw = -chg_kw
                    rem_dn = max(0.0, rem_dn - chg_kw)
                p_da[t] = da_kw

                if da_kw >= 0.0:
                    soc_next = soc - (block_ps[offset] + da_kw) * dt_hours / eta_d
                else:
                    soc_next = (
                        soc
                        - block_ps[offset] * dt_hours / eta_d
                        + (-da_kw) * dt_hours * eta_c
                    )

                rem_soc_up = max(0.0, min(soc, soc_next) - soc_min - fcr_up_kwh)
                rem_soc_dn = max(0.0, soc_max - max(soc, soc_next) - fcr_dn_kwh)

                au, mu, rem_up, rem_soc_up = _allocate_asymmetric_pair(
                    rem_up,
                    rem_soc_up,
                    is_upward=True,
                    eta=eta_d,
                    afrr_enabled=enable_afrr,
                    afrr_price=afrr_up_price[t],
                    afrr_reserve_h=afrr_h,
                    afrr_min_bid=afrr_min_bid,
                    mfrr_enabled=enable_mfrr,
                    mfrr_price=mfrr_up_price[t],
                    mfrr_reserve_h=mfrr_h,
                    mfrr_min_bid=mfrr_min_bid,
                )
                ad, md, rem_dn, rem_soc_dn = _allocate_asymmetric_pair(
                    rem_dn,
                    rem_soc_dn,
                    is_upward=False,
                    eta=eta_c,
                    afrr_enabled=enable_afrr,
                    afrr_price=afrr_down_price[t],
                    afrr_reserve_h=afrr_h,
                    afrr_min_bid=afrr_min_bid,
                    mfrr_enabled=enable_mfrr,
                    mfrr_price=mfrr_down_price[t],
                    mfrr_reserve_h=mfrr_h,
                    mfrr_min_bid=mfrr_min_bid,
                )
                p_afrr_up[t] = au
                p_mfrr_up[t] = mu
                p_afrr_down[t] = ad
                p_mfrr_down[t] = md

                soc = max(soc_min, min(soc_max, soc_next))
        else:
            # Peak shaving + DA + asymmetric reserves first; residual symmetric FCR after
            res_up_pw = [0.0] * b_len
            res_dn_pw = [0.0] * b_len
            res_soc_up = [0.0] * b_len
            res_soc_dn = [0.0] * b_len

            for offset in range(b_len):
                t = b_start + offset
                scheduled_soc[t] = soc

                max_ps_soc = max(0.0, (soc - soc_min) * eta_d / dt_hours)
                ps_kw = min(ps_need[offset], eff_dis_max, max_ps_soc)
                p_peak_shave[t] = ps_kw

                rem_up = max(0.0, eff_dis_max - ps_kw)
                rem_dn = eff_chg_max
                soc_after_ps = soc - ps_kw * dt_hours / eta_d

                if mode == "da_first":
                    up_hurdle = 0.0
                    dn_hurdle = 0.0
                else:
                    up_hurdle = max(
                        afrr_up_price[t] if enable_afrr else 0.0,
                        mfrr_up_price[t] if enable_mfrr else 0.0,
                    )
                    dn_hurdle = max(
                        afrr_down_price[t] if enable_afrr else 0.0,
                        mfrr_down_price[t] if enable_mfrr else 0.0,
                    )

                da_kw = 0.0
                if (
                    enable_da
                    and da_dis_val[t] > up_hurdle
                    and rem_up > 0.0
                    and soc_after_ps > soc_min
                ):
                    da_kw = min(rem_up, (soc_after_ps - soc_min) * eta_d / dt_hours)
                    rem_up = max(0.0, rem_up - da_kw)
                elif (
                    enable_da
                    and da_chg_val[t] > dn_hurdle
                    and rem_dn > 0.0
                    and soc_after_ps < soc_max
                    and ps_kw == 0.0
                ):
                    chg_kw = min(rem_dn, (soc_max - soc_after_ps) / (dt_hours * eta_c))
                    da_kw = -chg_kw
                    rem_dn = max(0.0, rem_dn - chg_kw)
                p_da[t] = da_kw

                if da_kw >= 0.0:
                    soc_next = soc - (ps_kw + da_kw) * dt_hours / eta_d
                else:
                    soc_next = (
                        soc - ps_kw * dt_hours / eta_d + (-da_kw) * dt_hours * eta_c
                    )

                rem_s_up = max(0.0, min(soc, soc_next) - soc_min)
                rem_s_dn = max(0.0, soc_max - max(soc, soc_next))

                au, mu, rem_up, rem_s_up = _allocate_asymmetric_pair(
                    rem_up,
                    rem_s_up,
                    is_upward=True,
                    eta=eta_d,
                    afrr_enabled=enable_afrr,
                    afrr_price=afrr_up_price[t],
                    afrr_reserve_h=afrr_h,
                    afrr_min_bid=afrr_min_bid,
                    mfrr_enabled=enable_mfrr,
                    mfrr_price=mfrr_up_price[t],
                    mfrr_reserve_h=mfrr_h,
                    mfrr_min_bid=mfrr_min_bid,
                )
                ad, md, rem_dn, rem_s_dn = _allocate_asymmetric_pair(
                    rem_dn,
                    rem_s_dn,
                    is_upward=False,
                    eta=eta_c,
                    afrr_enabled=enable_afrr,
                    afrr_price=afrr_down_price[t],
                    afrr_reserve_h=afrr_h,
                    afrr_min_bid=afrr_min_bid,
                    mfrr_enabled=enable_mfrr,
                    mfrr_price=mfrr_down_price[t],
                    mfrr_reserve_h=mfrr_h,
                    mfrr_min_bid=mfrr_min_bid,
                )
                p_afrr_up[t] = au
                p_mfrr_up[t] = mu
                p_afrr_down[t] = ad
                p_mfrr_down[t] = md

                res_up_pw[offset] = rem_up
                res_dn_pw[offset] = rem_dn
                res_soc_up[offset] = rem_s_up
                res_soc_dn[offset] = rem_s_dn

                soc = max(soc_min, min(soc_max, soc_next))

            if enable_fcr and avg_fcr > 0.0:
                fcr_res = min(eff_dis_max, eff_chg_max)
                for offset in range(b_len):
                    if ler_h > 0.0:
                        s_up_cap = res_soc_up[offset] * eta_d / ler_h
                        s_dn_cap = res_soc_dn[offset] / (ler_h * eta_c)
                    else:
                        s_up_cap = res_up_pw[offset]
                        s_dn_cap = res_dn_pw[offset]
                    fcr_res = min(
                        fcr_res,
                        res_up_pw[offset],
                        res_dn_pw[offset],
                        s_up_cap,
                        s_dn_cap,
                    )
                if fcr_res > 0.0 and not (
                    fcr_min_bid > 0.0 and fcr_res + _tol(fcr_min_bid) < fcr_min_bid
                ):
                    for offset in range(b_len):
                        p_fcr[b_start + offset] = fcr_res

    p_da_export = [val if val > 0.0 else 0.0 for val in p_da]
    p_da_import = [-val if val < 0.0 else 0.0 for val in p_da]

    return {
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "p_fcr_kw": p_fcr,
        "p_afrr_up_kw": p_afrr_up,
        "p_afrr_down_kw": p_afrr_down,
        "p_mfrr_up_kw": p_mfrr_up,
        "p_mfrr_down_kw": p_mfrr_down,
        "p_da_kw": p_da,
        "p_da_export_kw": p_da_export,
        "p_da_import_kw": p_da_import,
        "p_peak_shave_kw": p_peak_shave,
        "scheduled_soc_kwh": scheduled_soc,
        "strategy_mode": mode,
    }


def allocate_ancillary_stack(params: dict[str, Any]) -> dict[str, Any]:
    """Allocate co-stacked FCR, aFRR, mFRR, DA arbitrage, and peak-shaving bids.

    Evaluates feasible candidate stacking policies (reserve-priority with LER band
    protection, marginal-value co-stacking, and DA-first with residual reserve
    stacking) in O(N) time and selects the highest expected net-value schedule while
    guaranteeing power ceilings, FCR block constancy, min-bid rules, and LER SoC
    headroom.

    Args:
        params: Dictionary with BESS specs, market prices (``fcr_capacity_eur_per_mw_h``,
            ``afrr_up_capacity_eur_per_mw_h``, ``afrr_down_capacity_eur_per_mw_h``,
            ``mfrr_up_capacity_eur_per_mw_h``, ``mfrr_down_capacity_eur_per_mw_h``,
            ``da_price_eur_per_mwh``), optional ``site_load_kw``, ``peak_threshold_kw``,
            ``capacity_tariff_eur_per_kw``, ``degradation_eur_per_kwh``, and service
            enable flags (``enable_fcr``, ``enable_afrr``, ``enable_mfrr``,
            ``enable_da``, ``enable_peak_shaving``).

    Returns:
        Dictionary containing allocated per-step power series (kW), ``scheduled_soc_kwh``,
        volume totals (MW-h / kWh), expected value summary (EUR), and ``strategy_mode``.
    """
    p = _require_dict(params)
    specs = _parse_battery_specs(p)
    n_steps = _infer_horizon_length(p, _PRICE_AND_LOAD_KEYS)

    fcr_price = _get_series_or_zeros(
        p, "fcr_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    afrr_up_price = _get_series_or_zeros(
        p, "afrr_up_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    afrr_down_price = _get_series_or_zeros(
        p, "afrr_down_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    mfrr_up_price = _get_series_or_zeros(
        p, "mfrr_up_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    mfrr_down_price = _get_series_or_zeros(
        p, "mfrr_down_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    da_price = _get_series_or_zeros(p, "da_price_eur_per_mwh", n_steps)

    site_load: list[float] | None = None
    if p.get("site_load_kw") is not None:
        site_load = _validate_series(
            p["site_load_kw"], "site_load_kw", expected_len=n_steps, min_value=0.0
        )

    peak_threshold_kw = _get_optional_float(p, "peak_threshold_kw", None, min_value=0.0)
    capacity_tariff_opt = _get_optional_float(
        p,
        "capacity_tariff_eur_per_kw",
        _DEFAULT_CAPACITY_TARIFF_EUR_PER_KW,
        min_value=0.0,
    )
    degradation_opt = _get_optional_float(
        p, "degradation_eur_per_kwh", _DEFAULT_DEGRADATION_EUR_PER_KWH, min_value=0.0
    )
    assert capacity_tariff_opt is not None and degradation_opt is not None

    enable_fcr = _validate_bool(p, "enable_fcr", True)
    enable_afrr = _validate_bool(p, "enable_afrr", True)
    enable_mfrr = _validate_bool(p, "enable_mfrr", True)
    enable_da = _validate_bool(p, "enable_da", True)
    enable_peak_shaving = _validate_bool(p, "enable_peak_shaving", True)

    dt_hours: float = specs["dt_hours"]
    eta_c: float = specs["eta_charge"]
    eta_d: float = specs["eta_discharge"]

    da_dis_val, da_chg_val = _compute_da_marginal_signals(
        da_price,
        dt_hours,
        eta_c,
        eta_d,
        degradation_opt,
        enable_da,
    )

    any_ancillary = enable_fcr or enable_afrr or enable_mfrr
    modes: tuple[str, ...] = (
        ("reserve_priority", "marginal_value", "da_first")
        if any_ancillary and enable_da
        else ("marginal_value",)
        if any_ancillary
        else ("da_first",)
    )

    best_schedule: dict[str, Any] | None = None
    best_scores: dict[str, float] | None = None

    for mode in modes:
        cand = _run_allocation_pass(
            mode=mode,
            specs=specs,
            n_steps=n_steps,
            fcr_price=fcr_price,
            afrr_up_price=afrr_up_price,
            afrr_down_price=afrr_down_price,
            mfrr_up_price=mfrr_up_price,
            mfrr_down_price=mfrr_down_price,
            da_dis_val=da_dis_val,
            da_chg_val=da_chg_val,
            site_load=site_load,
            peak_threshold_kw=peak_threshold_kw,
            enable_fcr=enable_fcr,
            enable_afrr=enable_afrr,
            enable_mfrr=enable_mfrr,
            enable_da=enable_da,
            enable_peak_shaving=enable_peak_shaving,
        )
        scores = _score_candidate_schedule(
            cand,
            dt_hours=dt_hours,
            fcr_price=fcr_price,
            afrr_up_price=afrr_up_price,
            afrr_down_price=afrr_down_price,
            mfrr_up_price=mfrr_up_price,
            mfrr_down_price=mfrr_down_price,
            da_price=da_price,
            site_load=site_load,
            capacity_tariff_eur_per_kw=capacity_tariff_opt,
            degradation_eur_per_kwh=degradation_opt,
        )
        if best_scores is None or scores["expected_net_value_eur"] > best_scores[
            "expected_net_value_eur"
        ] + _tol(max(1.0, abs(best_scores["expected_net_value_eur"]))):
            best_schedule = cand
            best_scores = scores

    assert best_schedule is not None and best_scores is not None

    scale_mw_h = dt_hours / 1000.0
    return {
        **best_schedule,
        "total_fcr_mw_h": math.fsum(best_schedule["p_fcr_kw"]) * scale_mw_h,
        "total_afrr_up_mw_h": math.fsum(best_schedule["p_afrr_up_kw"]) * scale_mw_h,
        "total_afrr_down_mw_h": math.fsum(best_schedule["p_afrr_down_kw"]) * scale_mw_h,
        "total_mfrr_up_mw_h": math.fsum(best_schedule["p_mfrr_up_kw"]) * scale_mw_h,
        "total_mfrr_down_mw_h": math.fsum(best_schedule["p_mfrr_down_kw"]) * scale_mw_h,
        "total_da_export_kwh": math.fsum(best_schedule["p_da_export_kw"]) * dt_hours,
        "total_da_import_kwh": math.fsum(best_schedule["p_da_import_kw"]) * dt_hours,
        "total_peak_shave_kwh": math.fsum(best_schedule["p_peak_shave_kw"]) * dt_hours,
        "expected_capacity_revenue_eur": best_scores["expected_capacity_revenue_eur"],
        "expected_da_arbitrage_eur": best_scores["expected_da_arbitrage_eur"],
        "expected_peak_shaving_savings_eur": best_scores[
            "expected_peak_shaving_savings_eur"
        ],
    }


# ---------------------------------------------------------------------------
# 3. Physical Activation & LER Recovery Simulator
# ---------------------------------------------------------------------------


def simulate_ancillary_service_stack(params: dict[str, Any]) -> dict[str, Any]:
    """Simulate physical BESS SoC dynamics under reserve activations and LER recovery.

    Tracks per-service delivered vs undelivered (shortfall) activation energy,
    automatic FCR Cooperation LER SoC-recovery recharging/discharging when SoC
    drifts outside the target LER band, availability factor, non-delivery penalties,
    throughput-based degradation cost, and exact battery SoC energy conservation.

    Args:
        params: Dictionary with BESS specs, scheduled power series (``p_fcr_kw``,
            ``p_afrr_up_kw``, ``p_afrr_down_kw``, ``p_mfrr_up_kw``, ``p_mfrr_down_kw``,
            ``p_da_kw`` or ``p_da_export_kw``/``p_da_import_kw``, ``p_peak_shave_kw``),
            activation fractions (``fcr_activation_frac`` in ``[-1, 1]``,
            ``afrr_up_activation_frac``, ``afrr_down_activation_frac``,
            ``mfrr_up_activation_frac``, ``mfrr_down_activation_frac`` in ``[0, 1]``),
            optional ``enable_ler_recovery``, ``ler_recovery_power_kw``,
            ``non_delivery_penalty_eur_per_kwh``, and ``degradation_eur_per_kwh``.

    Returns:
        Dictionary with SoC trajectory, delivered/shortfall energy series and totals,
        ``availability_factor``, ``non_delivery_penalty_eur``, ``degradation_cost_eur``,
        and ``energy_reconciled``.
    """
    p = _require_dict(params)
    specs = _parse_battery_specs(p)
    n_steps = _infer_horizon_length(p, (*_BID_KEYS, *_ACTIVATION_KEYS))

    p_fcr = _get_series_or_zeros(p, "p_fcr_kw", n_steps, min_value=0.0)
    p_afrr_up = _get_series_or_zeros(p, "p_afrr_up_kw", n_steps, min_value=0.0)
    p_afrr_down = _get_series_or_zeros(p, "p_afrr_down_kw", n_steps, min_value=0.0)
    p_mfrr_up = _get_series_or_zeros(p, "p_mfrr_up_kw", n_steps, min_value=0.0)
    p_mfrr_down = _get_series_or_zeros(p, "p_mfrr_down_kw", n_steps, min_value=0.0)
    _, p_da_export, p_da_import = _extract_da_export_import(p, n_steps)
    p_peak_shave = _get_series_or_zeros(p, "p_peak_shave_kw", n_steps, min_value=0.0)

    fcr_act = _get_series_or_zeros(
        p, "fcr_activation_frac", n_steps, min_value=-1.0, max_value=1.0
    )
    afrr_up_act = _get_series_or_zeros(
        p, "afrr_up_activation_frac", n_steps, min_value=0.0, max_value=1.0
    )
    afrr_dn_act = _get_series_or_zeros(
        p, "afrr_down_activation_frac", n_steps, min_value=0.0, max_value=1.0
    )
    mfrr_up_act = _get_series_or_zeros(
        p, "mfrr_up_activation_frac", n_steps, min_value=0.0, max_value=1.0
    )
    mfrr_dn_act = _get_series_or_zeros(
        p, "mfrr_down_activation_frac", n_steps, min_value=0.0, max_value=1.0
    )

    enable_ler_recovery = _validate_bool(p, "enable_ler_recovery", True)
    ler_recovery_power_kw = _get_optional_float(
        p, "ler_recovery_power_kw", None, min_value=0.0
    )
    penalty_rate_opt = _get_optional_float(
        p,
        "non_delivery_penalty_eur_per_kwh",
        _DEFAULT_NON_DELIVERY_PENALTY_EUR_PER_KWH,
        min_value=0.0,
    )
    degradation_opt = _get_optional_float(
        p, "degradation_eur_per_kwh", _DEFAULT_DEGRADATION_EUR_PER_KWH, min_value=0.0
    )
    assert penalty_rate_opt is not None and degradation_opt is not None

    energy_cap: float = specs["energy_capacity_kwh"]
    eff_dis_max: float = specs["effective_p_discharge_max_kw"]
    eff_chg_max: float = specs["effective_p_charge_max_kw"]
    soc_min: float = specs["soc_min_kwh"]
    soc_max: float = specs["soc_max_kwh"]
    soc_init: float = specs["soc_initial_kwh"]
    eta_c: float = specs["eta_charge"]
    eta_d: float = specs["eta_discharge"]
    dt_hours: float = specs["dt_hours"]
    ler_h: float = specs["fcr_ler_duration_h"]

    soc_trajectory: list[float] = [soc_init]
    charge_kw_list: list[float] = []
    discharge_kw_list: list[float] = []
    ler_recovery_kw_list: list[float] = []

    del_fcr_up_list: list[float] = []
    del_fcr_dn_list: list[float] = []
    del_afrr_up_list: list[float] = []
    del_afrr_dn_list: list[float] = []
    del_mfrr_up_list: list[float] = []
    del_mfrr_dn_list: list[float] = []
    del_da_exp_list: list[float] = []
    del_da_imp_list: list[float] = []
    del_ps_list: list[float] = []
    shortfall_kw_list: list[float] = []

    req_act_kwh_terms: list[float] = []
    del_act_kwh_terms: list[float] = []
    sf_act_kwh_terms: list[float] = []
    charge_kwh_terms: list[float] = []
    discharge_kwh_terms: list[float] = []
    ler_rec_chg_kwh_terms: list[float] = []
    ler_rec_dis_kwh_terms: list[float] = []
    soc_delta_terms: list[float] = []

    # Neumaier compensated running sum for bit-accurate SoC tracking over 35,040+ steps
    soc_running = soc_init
    soc_comp = 0.0

    for t in range(n_steps):
        soc = soc_running + soc_comp

        req_fcr_up = p_fcr[t] * (fcr_act[t] if fcr_act[t] > 0.0 else 0.0)
        req_fcr_dn = p_fcr[t] * (-fcr_act[t] if fcr_act[t] < 0.0 else 0.0)
        req_afrr_up = p_afrr_up[t] * afrr_up_act[t]
        req_afrr_dn = p_afrr_down[t] * afrr_dn_act[t]
        req_mfrr_up = p_mfrr_up[t] * mfrr_up_act[t]
        req_mfrr_dn = p_mfrr_down[t] * mfrr_dn_act[t]
        req_da_exp = p_da_export[t]
        req_da_imp = p_da_import[t]
        req_ps = p_peak_shave[t]

        req_dis_total = math.fsum(
            [req_fcr_up, req_afrr_up, req_mfrr_up, req_da_exp, req_ps]
        )
        req_chg_total = math.fsum([req_fcr_dn, req_afrr_dn, req_mfrr_dn, req_da_imp])
        net_req_kw = req_dis_total - req_chg_total

        max_phys_dis_kw = min(eff_dis_max, max(0.0, (soc - soc_min) * eta_d / dt_hours))
        max_phys_chg_kw = min(
            eff_chg_max, max(0.0, (soc_max - soc) / (dt_hours * eta_c))
        )

        del_fcr_up = req_fcr_up
        del_fcr_dn = req_fcr_dn
        del_afrr_up = req_afrr_up
        del_afrr_dn = req_afrr_dn
        del_mfrr_up = req_mfrr_up
        del_mfrr_dn = req_mfrr_dn
        del_da_exp = req_da_exp
        del_da_imp = req_da_imp
        del_ps = req_ps
        sf_res_kw = 0.0

        if net_req_kw >= 0.0:
            actual_dis_kw = min(net_req_kw, max_phys_dis_kw)
            actual_chg_kw = 0.0
            rem_sf = max(0.0, net_req_kw - actual_dis_kw)
            if rem_sf > 0.0:
                # Shed voluntary DA/peak-shaving first, then mFRR -> aFRR -> FCR
                cut = min(rem_sf, del_da_exp)
                del_da_exp -= cut
                rem_sf -= cut

                cut = min(rem_sf, del_ps)
                del_ps -= cut
                rem_sf -= cut

                cut = min(rem_sf, del_mfrr_up)
                del_mfrr_up -= cut
                rem_sf -= cut
                sf_res_kw += cut

                cut = min(rem_sf, del_afrr_up)
                del_afrr_up -= cut
                rem_sf -= cut
                sf_res_kw += cut

                cut = min(rem_sf, del_fcr_up)
                del_fcr_up -= cut
                rem_sf -= cut
                sf_res_kw += cut
        else:
            need_chg = -net_req_kw
            actual_chg_kw = min(need_chg, max_phys_chg_kw)
            actual_dis_kw = 0.0
            rem_sf = max(0.0, need_chg - actual_chg_kw)
            if rem_sf > 0.0:
                cut = min(rem_sf, del_da_imp)
                del_da_imp -= cut
                rem_sf -= cut

                cut = min(rem_sf, del_mfrr_dn)
                del_mfrr_dn -= cut
                rem_sf -= cut
                sf_res_kw += cut

                cut = min(rem_sf, del_afrr_dn)
                del_afrr_dn -= cut
                rem_sf -= cut
                sf_res_kw += cut

                cut = min(rem_sf, del_fcr_dn)
                del_fcr_dn -= cut
                rem_sf -= cut
                sf_res_kw += cut

        # Automatic FCR Cooperation LER SoC-recovery recharge / discharge
        rec_kw = 0.0
        if enable_ler_recovery and ler_h > 0.0:
            p_fcr_ref = (
                p_fcr[t]
                if p_fcr[t] > 0.0
                else (p_fcr[t + 1] if t + 1 < n_steps else 0.0)
            )
            if p_fcr_ref > 0.0:
                soc_post_act = (
                    soc
                    + actual_chg_kw * dt_hours * eta_c
                    - actual_dis_kw * dt_hours / eta_d
                )
                ler_low = soc_min + ler_h * p_fcr_ref / eta_d
                ler_high = soc_max - ler_h * p_fcr_ref * eta_c
                if ler_low > ler_high:
                    mid_ler = 0.5 * (ler_low + ler_high)
                    ler_low = mid_ler
                    ler_high = mid_ler

                if soc_post_act < ler_low and actual_dis_kw == 0.0:
                    avail_chg = max(0.0, eff_chg_max - actual_chg_kw)
                    if ler_recovery_power_kw is not None:
                        avail_chg = min(avail_chg, ler_recovery_power_kw)
                    need_rec_chg = (ler_low - soc_post_act) / (dt_hours * eta_c)
                    max_to_max = max(0.0, (soc_max - soc_post_act) / (dt_hours * eta_c))
                    rec_chg = min(need_rec_chg, avail_chg, max_to_max)
                    if rec_chg > 0.0:
                        actual_chg_kw += rec_chg
                        rec_kw = -rec_chg
                elif soc_post_act > ler_high and actual_chg_kw == 0.0:
                    avail_dis = max(0.0, eff_dis_max - actual_dis_kw)
                    if ler_recovery_power_kw is not None:
                        avail_dis = min(avail_dis, ler_recovery_power_kw)
                    need_rec_dis = (soc_post_act - ler_high) * eta_d / dt_hours
                    max_to_min = max(0.0, (soc_post_act - soc_min) * eta_d / dt_hours)
                    rec_dis = min(need_rec_dis, avail_dis, max_to_min)
                    if rec_dis > 0.0:
                        actual_dis_kw += rec_dis
                        rec_kw = rec_dis

        # Exact boundary guard (adjusts physical flow rather than silently clamping SoC)
        chg_kwh = actual_chg_kw * dt_hours
        dis_kwh = actual_dis_kw * dt_hours
        delta_soc = chg_kwh * eta_c - dis_kwh / eta_d
        if soc + delta_soc < soc_min:
            dis_kwh = max(0.0, (soc - soc_min) * eta_d)
            actual_dis_kw = dis_kwh / dt_hours
            delta_soc = chg_kwh * eta_c - dis_kwh / eta_d
        elif soc + delta_soc > soc_max:
            chg_kwh = max(0.0, (soc_max - soc) / eta_c)
            actual_chg_kw = chg_kwh / dt_hours
            delta_soc = chg_kwh * eta_c - dis_kwh / eta_d

        # Neumaier update
        next_running = soc_running + delta_soc
        if abs(soc_running) >= abs(delta_soc):
            soc_comp += (soc_running - next_running) + delta_soc
        else:
            soc_comp += (delta_soc - next_running) + soc_running
        soc_running = next_running
        soc_next = soc_running + soc_comp

        soc_trajectory.append(soc_next)
        charge_kw_list.append(actual_chg_kw)
        discharge_kw_list.append(actual_dis_kw)
        ler_recovery_kw_list.append(rec_kw)
        del_fcr_up_list.append(del_fcr_up)
        del_fcr_dn_list.append(del_fcr_dn)
        del_afrr_up_list.append(del_afrr_up)
        del_afrr_dn_list.append(del_afrr_dn)
        del_mfrr_up_list.append(del_mfrr_up)
        del_mfrr_dn_list.append(del_mfrr_dn)
        del_da_exp_list.append(del_da_exp)
        del_da_imp_list.append(del_da_imp)
        del_ps_list.append(del_ps)
        shortfall_kw_list.append(sf_res_kw)

        req_act_kwh_terms.append(
            math.fsum(
                [
                    req_fcr_up,
                    req_fcr_dn,
                    req_afrr_up,
                    req_afrr_dn,
                    req_mfrr_up,
                    req_mfrr_dn,
                ]
            )
            * dt_hours
        )
        del_act_kwh_terms.append(
            math.fsum(
                [
                    del_fcr_up,
                    del_fcr_dn,
                    del_afrr_up,
                    del_afrr_dn,
                    del_mfrr_up,
                    del_mfrr_dn,
                ]
            )
            * dt_hours
        )
        sf_act_kwh_terms.append(sf_res_kw * dt_hours)
        charge_kwh_terms.append(chg_kwh)
        discharge_kwh_terms.append(dis_kwh)
        if rec_kw < 0.0:
            ler_rec_chg_kwh_terms.append(-rec_kw * dt_hours)
        elif rec_kw > 0.0:
            ler_rec_dis_kwh_terms.append(rec_kw * dt_hours)
        soc_delta_terms.append(delta_soc)

    soc_final = soc_trajectory[-1]
    expected_soc_final = soc_init + math.fsum(soc_delta_terms)
    soc_residual = soc_final - expected_soc_final

    total_charge_kwh = math.fsum(charge_kwh_terms)
    total_discharge_kwh = math.fsum(discharge_kwh_terms)
    total_throughput_kwh = math.fsum([total_charge_kwh, total_discharge_kwh])

    energy_scale = max(energy_cap, total_charge_kwh, total_discharge_kwh)
    energy_reconciled = _is_close(soc_final, expected_soc_final, scale=energy_scale)

    requested_act_kwh = math.fsum(req_act_kwh_terms)
    delivered_act_kwh = math.fsum(del_act_kwh_terms)
    shortfall_act_kwh = math.fsum(sf_act_kwh_terms)
    availability_factor = (
        max(0.0, min(1.0, delivered_act_kwh / requested_act_kwh))
        if requested_act_kwh > 0.0
        else 1.0
    )

    non_delivery_penalty_eur = shortfall_act_kwh * penalty_rate_opt
    degradation_cost_eur = total_throughput_kwh * degradation_opt

    return {
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "soc_initial_kwh": soc_init,
        "soc_final_kwh": soc_final,
        "soc_trajectory_kwh": soc_trajectory,
        "charge_kw": charge_kw_list,
        "discharge_kw": discharge_kw_list,
        "ler_recovery_kw": ler_recovery_kw_list,
        "delivered_fcr_up_kw": del_fcr_up_list,
        "delivered_fcr_down_kw": del_fcr_dn_list,
        "delivered_afrr_up_kw": del_afrr_up_list,
        "delivered_afrr_down_kw": del_afrr_dn_list,
        "delivered_mfrr_up_kw": del_mfrr_up_list,
        "delivered_mfrr_down_kw": del_mfrr_dn_list,
        "delivered_da_export_kw": del_da_exp_list,
        "delivered_da_import_kw": del_da_imp_list,
        "delivered_peak_shave_kw": del_ps_list,
        "shortfall_kw": shortfall_kw_list,
        "requested_activation_kwh": requested_act_kwh,
        "delivered_activation_kwh": delivered_act_kwh,
        "shortfall_activation_kwh": shortfall_act_kwh,
        "availability_factor": availability_factor,
        "non_delivery_penalty_eur": non_delivery_penalty_eur,
        "total_charge_kwh": total_charge_kwh,
        "total_discharge_kwh": total_discharge_kwh,
        "total_throughput_kwh": total_throughput_kwh,
        "ler_recovery_charge_kwh": math.fsum(ler_rec_chg_kwh_terms),
        "ler_recovery_discharge_kwh": math.fsum(ler_rec_dis_kwh_terms),
        "degradation_cost_eur": degradation_cost_eur,
        "soc_balance_residual_kwh": soc_residual,
        "energy_reconciled": energy_reconciled,
    }


# ---------------------------------------------------------------------------
# 4. Unified Multi-Market Revenue Breakdown & Stacking Uplift Orchestrator
# ---------------------------------------------------------------------------


def evaluate_ancillary_stack_value(params: dict[str, Any]) -> dict[str, Any]:
    """Orchestrate allocation, feasibility, activation simulation, and valuation.

    Computes itemized capacity, activation-energy, DA arbitrage, and peak-shaving
    revenues alongside non-delivery penalties, degradation cost, exact revenue
    reconciliation, and stacking uplift versus a DA-only baseline.

    Args:
        params: Dictionary with BESS specs, market prices, optional activation
            fractions, optional ``site_load_kw``/``peak_threshold_kw``/
            ``capacity_tariff_eur_per_kw``, optional ``degradation_eur_per_kwh`` and
            ``non_delivery_penalty_eur_per_kwh``. If explicit bid series are omitted,
            ``allocate_ancillary_stack`` is invoked automatically.

    Returns:
        Dictionary with itemized EUR revenues/costs, ``net_value_eur``,
        ``revenue_reconciled``, DA-only baseline comparison (``da_only_net_value_eur``,
        ``stacking_uplift_eur``, ``stacking_uplift_pct``), and nested ``allocation``,
        ``feasibility``, and ``simulation`` results.
    """
    p = _require_dict(params)
    specs = _parse_battery_specs(p)
    n_steps = _infer_horizon_length(
        p, (*_PRICE_AND_LOAD_KEYS, *_BID_KEYS, *_ACTIVATION_KEYS, "soc_kwh")
    )

    fcr_cap_price = _get_series_or_zeros(
        p, "fcr_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    afrr_up_cap_price = _get_series_or_zeros(
        p, "afrr_up_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    afrr_down_cap_price = _get_series_or_zeros(
        p, "afrr_down_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    mfrr_up_cap_price = _get_series_or_zeros(
        p, "mfrr_up_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    mfrr_down_cap_price = _get_series_or_zeros(
        p, "mfrr_down_capacity_eur_per_mw_h", n_steps, min_value=0.0
    )
    da_price = _get_series_or_zeros(p, "da_price_eur_per_mwh", n_steps)

    afrr_up_en_price = (
        _validate_series(
            p["afrr_up_energy_eur_per_mwh"],
            "afrr_up_energy_eur_per_mwh",
            expected_len=n_steps,
        )
        if p.get("afrr_up_energy_eur_per_mwh") is not None
        else da_price
    )
    afrr_down_en_price = (
        _validate_series(
            p["afrr_down_energy_eur_per_mwh"],
            "afrr_down_energy_eur_per_mwh",
            expected_len=n_steps,
        )
        if p.get("afrr_down_energy_eur_per_mwh") is not None
        else da_price
    )
    mfrr_up_en_price = (
        _validate_series(
            p["mfrr_up_energy_eur_per_mwh"],
            "mfrr_up_energy_eur_per_mwh",
            expected_len=n_steps,
        )
        if p.get("mfrr_up_energy_eur_per_mwh") is not None
        else da_price
    )
    mfrr_down_en_price = (
        _validate_series(
            p["mfrr_down_energy_eur_per_mwh"],
            "mfrr_down_energy_eur_per_mwh",
            expected_len=n_steps,
        )
        if p.get("mfrr_down_energy_eur_per_mwh") is not None
        else da_price
    )

    site_load: list[float] | None = None
    if p.get("site_load_kw") is not None:
        site_load = _validate_series(
            p["site_load_kw"], "site_load_kw", expected_len=n_steps, min_value=0.0
        )

    capacity_tariff_opt = _get_optional_float(
        p,
        "capacity_tariff_eur_per_kw",
        _DEFAULT_CAPACITY_TARIFF_EUR_PER_KW,
        min_value=0.0,
    )
    assert capacity_tariff_opt is not None

    has_explicit_bids = any(p.get(key) is not None for key in _BID_KEYS)
    if has_explicit_bids:
        p_fcr = _get_series_or_zeros(p, "p_fcr_kw", n_steps, min_value=0.0)
        p_afrr_up = _get_series_or_zeros(p, "p_afrr_up_kw", n_steps, min_value=0.0)
        p_afrr_down = _get_series_or_zeros(p, "p_afrr_down_kw", n_steps, min_value=0.0)
        p_mfrr_up = _get_series_or_zeros(p, "p_mfrr_up_kw", n_steps, min_value=0.0)
        p_mfrr_down = _get_series_or_zeros(p, "p_mfrr_down_kw", n_steps, min_value=0.0)
        p_da, p_da_export, p_da_import = _extract_da_export_import(p, n_steps)
        p_peak_shave = _get_series_or_zeros(
            p, "p_peak_shave_kw", n_steps, min_value=0.0
        )
        allocation: dict[str, Any] = {
            "n_steps": n_steps,
            "dt_hours": specs["dt_hours"],
            "p_fcr_kw": p_fcr,
            "p_afrr_up_kw": p_afrr_up,
            "p_afrr_down_kw": p_afrr_down,
            "p_mfrr_up_kw": p_mfrr_up,
            "p_mfrr_down_kw": p_mfrr_down,
            "p_da_kw": p_da,
            "p_da_export_kw": p_da_export,
            "p_da_import_kw": p_da_import,
            "p_peak_shave_kw": p_peak_shave,
            "strategy_mode": "explicit",
        }
    else:
        allocation = allocate_ancillary_stack(p)
        p_fcr = allocation["p_fcr_kw"]
        p_afrr_up = allocation["p_afrr_up_kw"]
        p_afrr_down = allocation["p_afrr_down_kw"]
        p_mfrr_up = allocation["p_mfrr_up_kw"]
        p_mfrr_down = allocation["p_mfrr_down_kw"]
        p_da_export = allocation["p_da_export_kw"]
        p_da_import = allocation["p_da_import_kw"]
        p_peak_shave = allocation["p_peak_shave_kw"]

    sim_params: dict[str, Any] = {
        **p,
        "p_fcr_kw": p_fcr,
        "p_afrr_up_kw": p_afrr_up,
        "p_afrr_down_kw": p_afrr_down,
        "p_mfrr_up_kw": p_mfrr_up,
        "p_mfrr_down_kw": p_mfrr_down,
        "p_da_export_kw": p_da_export,
        "p_da_import_kw": p_da_import,
        "p_peak_shave_kw": p_peak_shave,
    }
    sim_params.pop("p_da_kw", None)
    simulation = simulate_ancillary_service_stack(sim_params)

    soc_for_feas: list[float] = (
        allocation["scheduled_soc_kwh"]
        if "scheduled_soc_kwh" in allocation
        else (
            p["soc_kwh"]
            if p.get("soc_kwh") is not None
            else simulation["soc_trajectory_kwh"][:-1]
        )
    )
    feas_params: dict[str, Any] = {
        **p,
        "p_fcr_kw": p_fcr,
        "p_afrr_up_kw": p_afrr_up,
        "p_afrr_down_kw": p_afrr_down,
        "p_mfrr_up_kw": p_mfrr_up,
        "p_mfrr_down_kw": p_mfrr_down,
        "p_da_export_kw": p_da_export,
        "p_da_import_kw": p_da_import,
        "p_peak_shave_kw": p_peak_shave,
        "soc_kwh": soc_for_feas,
    }
    feas_params.pop("p_da_kw", None)
    feasibility = validate_ancillary_stack_feasibility(feas_params)

    dt_hours: float = specs["dt_hours"]
    scale_mwh = dt_hours / 1000.0

    del_afrr_up: list[float] = simulation["delivered_afrr_up_kw"]
    del_afrr_dn: list[float] = simulation["delivered_afrr_down_kw"]
    del_mfrr_up: list[float] = simulation["delivered_mfrr_up_kw"]
    del_mfrr_dn: list[float] = simulation["delivered_mfrr_down_kw"]
    del_da_exp: list[float] = simulation["delivered_da_export_kw"]
    del_da_imp: list[float] = simulation["delivered_da_import_kw"]
    del_ps: list[float] = simulation["delivered_peak_shave_kw"]
    ler_rec_kw: list[float] = simulation["ler_recovery_kw"]

    fcr_capacity_eur = (
        math.fsum(p_fcr[t] * fcr_cap_price[t] for t in range(n_steps)) * scale_mwh
    )
    afrr_capacity_eur = (
        math.fsum(
            [
                math.fsum(p_afrr_up[t] * afrr_up_cap_price[t] for t in range(n_steps)),
                math.fsum(
                    p_afrr_down[t] * afrr_down_cap_price[t] for t in range(n_steps)
                ),
            ]
        )
        * scale_mwh
    )
    afrr_energy_eur = (
        math.fsum(
            (
                del_afrr_up[t] * afrr_up_en_price[t]
                - del_afrr_dn[t] * afrr_down_en_price[t]
            )
            for t in range(n_steps)
        )
        * scale_mwh
    )
    mfrr_capacity_eur = (
        math.fsum(
            [
                math.fsum(p_mfrr_up[t] * mfrr_up_cap_price[t] for t in range(n_steps)),
                math.fsum(
                    p_mfrr_down[t] * mfrr_down_cap_price[t] for t in range(n_steps)
                ),
            ]
        )
        * scale_mwh
    )
    mfrr_energy_eur = (
        math.fsum(
            (
                del_mfrr_up[t] * mfrr_up_en_price[t]
                - del_mfrr_dn[t] * mfrr_down_en_price[t]
            )
            for t in range(n_steps)
        )
        * scale_mwh
    )

    scheduled_da_eur = (
        math.fsum((del_da_exp[t] - del_da_imp[t]) * da_price[t] for t in range(n_steps))
        * scale_mwh
    )
    ler_recovery_energy_eur = (
        math.fsum(ler_rec_kw[t] * da_price[t] for t in range(n_steps)) * scale_mwh
    )
    da_arbitrage_eur = math.fsum([scheduled_da_eur, ler_recovery_energy_eur])

    peak_shaving_savings_eur = 0.0
    if site_load is not None and capacity_tariff_opt > 0.0:
        baseline_peak = max(site_load)
        shaved_peak = max(max(0.0, site_load[t] - del_ps[t]) for t in range(n_steps))
        peak_shaving_savings_eur = (
            max(0.0, baseline_peak - shaved_peak) * capacity_tariff_opt
        )

    gross_revenue_eur = math.fsum(
        [
            fcr_capacity_eur,
            afrr_capacity_eur,
            afrr_energy_eur,
            mfrr_capacity_eur,
            mfrr_energy_eur,
            da_arbitrage_eur,
            peak_shaving_savings_eur,
        ]
    )
    non_delivery_penalty_eur: float = simulation["non_delivery_penalty_eur"]
    degradation_cost_eur: float = simulation["degradation_cost_eur"]
    total_costs_eur = math.fsum([non_delivery_penalty_eur, degradation_cost_eur])
    net_value_eur = gross_revenue_eur - total_costs_eur

    reconciled_net = math.fsum(
        [
            fcr_capacity_eur,
            afrr_capacity_eur,
            afrr_energy_eur,
            mfrr_capacity_eur,
            mfrr_energy_eur,
            da_arbitrage_eur,
            peak_shaving_savings_eur,
            -non_delivery_penalty_eur,
            -degradation_cost_eur,
        ]
    )
    rev_scale = max(
        1.0, abs(gross_revenue_eur), abs(total_costs_eur), abs(net_value_eur)
    )
    revenue_reconciled = _is_close(net_value_eur, reconciled_net, scale=rev_scale)

    # DA-only baseline comparison (same BESS & DA prices, ancillary/peak-shaving disabled)
    da_only_alloc_params: dict[str, Any] = {
        "energy_capacity_kwh": specs["energy_capacity_kwh"],
        "p_charge_max_kw": specs["p_charge_max_kw"],
        "p_discharge_max_kw": specs["p_discharge_max_kw"],
        "soc_min_kwh": specs["soc_min_kwh"],
        "soc_max_kwh": specs["soc_max_kwh"],
        "soc_initial_kwh": specs["soc_initial_kwh"],
        "eta_charge": specs["eta_charge"],
        "eta_discharge": specs["eta_discharge"],
        "grid_import_limit_kw": p.get("grid_import_limit_kw"),
        "grid_export_limit_kw": p.get("grid_export_limit_kw"),
        "dt_hours": dt_hours,
        "enforce_fcr_blocks": False,
        "da_price_eur_per_mwh": da_price,
        "degradation_eur_per_kwh": p.get(
            "degradation_eur_per_kwh", _DEFAULT_DEGRADATION_EUR_PER_KWH
        ),
        "enable_fcr": False,
        "enable_afrr": False,
        "enable_mfrr": False,
        "enable_peak_shaving": False,
        "enable_da": True,
    }
    da_only_alloc = allocate_ancillary_stack(da_only_alloc_params)
    da_only_sim = simulate_ancillary_service_stack(
        {
            **da_only_alloc_params,
            "p_da_export_kw": da_only_alloc["p_da_export_kw"],
            "p_da_import_kw": da_only_alloc["p_da_import_kw"],
            "enable_ler_recovery": False,
        }
    )
    da_only_exp: list[float] = da_only_sim["delivered_da_export_kw"]
    da_only_imp: list[float] = da_only_sim["delivered_da_import_kw"]
    da_only_da_arbitrage_eur = (
        math.fsum(
            (da_only_exp[t] - da_only_imp[t]) * da_price[t] for t in range(n_steps)
        )
        * scale_mwh
    )
    da_only_degradation_cost_eur: float = da_only_sim["degradation_cost_eur"]
    da_only_net_value_eur = da_only_da_arbitrage_eur - da_only_degradation_cost_eur

    stacking_uplift_eur = net_value_eur - da_only_net_value_eur
    if abs(da_only_net_value_eur) > 1e-12:
        stacking_uplift_pct: float | None = (
            stacking_uplift_eur / abs(da_only_net_value_eur)
        ) * 100.0
    elif _is_close(stacking_uplift_eur, 0.0, scale=1.0):
        stacking_uplift_pct = 0.0
    else:
        stacking_uplift_pct = None

    return {
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "allocation": allocation,
        "feasibility": feasibility,
        "simulation": simulation,
        "feasible": feasibility["feasible"],
        "energy_reconciled": simulation["energy_reconciled"],
        "availability_factor": simulation["availability_factor"],
        "fcr_capacity_eur": fcr_capacity_eur,
        "afrr_capacity_eur": afrr_capacity_eur,
        "afrr_energy_eur": afrr_energy_eur,
        "mfrr_capacity_eur": mfrr_capacity_eur,
        "mfrr_energy_eur": mfrr_energy_eur,
        "da_arbitrage_eur": da_arbitrage_eur,
        "ler_recovery_energy_eur": ler_recovery_energy_eur,
        "peak_shaving_savings_eur": peak_shaving_savings_eur,
        "gross_revenue_eur": gross_revenue_eur,
        "non_delivery_penalty_eur": non_delivery_penalty_eur,
        "degradation_cost_eur": degradation_cost_eur,
        "total_costs_eur": total_costs_eur,
        "net_value_eur": net_value_eur,
        "revenue_reconciled": revenue_reconciled,
        "da_only_da_arbitrage_eur": da_only_da_arbitrage_eur,
        "da_only_degradation_cost_eur": da_only_degradation_cost_eur,
        "da_only_net_value_eur": da_only_net_value_eur,
        "stacking_uplift_eur": stacking_uplift_eur,
        "stacking_uplift_pct": stacking_uplift_pct,
    }
